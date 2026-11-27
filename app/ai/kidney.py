"""Model AI batu ginjal dari riset KK Desi Anggreani (CNN Autoencoder, EfficientNet-B3).

Arsitektur disalin dari DESI-ANGGREANI/notebook_components.py (varian C_full, seed 46,
protokol split grouped bebas duplikat). Input: slice CT aksial 2D, RGB 224x224, normalisasi ImageNet.
"""
from __future__ import annotations

import math
from pathlib import Path

import cv2
import numpy as np
import timm
import torch
from torch import nn
from torch.nn import functional as F

IMG_SIZE = 224
MEAN = np.array([0.485, 0.456, 0.406], dtype=np.float32)
STD = np.array([0.229, 0.224, 0.225], dtype=np.float32)


class DecoderBlock(nn.Module):
    def __init__(self, in_channels: int, out_channels: int) -> None:
        super().__init__()
        self.block = nn.Sequential(
            nn.Upsample(scale_factor=2, mode="nearest"),
            nn.Conv2d(in_channels, out_channels, kernel_size=3, padding=1, bias=False),
            nn.BatchNorm2d(out_channels), nn.ReLU(inplace=True),
        )

    def forward(self, features):
        return self.block(features)


class ConvDecoder(nn.Module):
    def __init__(self, latent_dim: int, feature_size: int, output_size: int = IMG_SIZE) -> None:
        super().__init__()
        num_upsamples = int(round(math.log2(output_size / feature_size)))
        channels = [latent_dim] + [max(latent_dim // 2 ** (i + 1), 16) for i in range(num_upsamples)]
        self.blocks = nn.Sequential(*[DecoderBlock(channels[i], channels[i + 1]) for i in range(num_upsamples)])
        self.output_conv = nn.Conv2d(channels[-1], 3, kernel_size=3, padding=1)
        self.output_size = output_size

    def forward(self, latent):
        reconstruction = self.output_conv(self.blocks(latent))
        if reconstruction.shape[-1] != self.output_size:
            reconstruction = F.interpolate(reconstruction, size=(self.output_size, self.output_size), mode="bilinear", align_corners=False)
        return torch.sigmoid(reconstruction)


class CNNAutoencoder(nn.Module):
    def __init__(self, backbone: str = "efficientnet_b3", num_classes: int = 2, latent_dim: int = 256, dropout: float = 0.1) -> None:
        super().__init__()
        self.encoder = timm.create_model(backbone, pretrained=False, features_only=True)
        with torch.no_grad():
            final_map = self.encoder(torch.randn(1, 3, IMG_SIZE, IMG_SIZE))[-1]
        encoder_channels, feature_size = final_map.shape[1], final_map.shape[2]
        self.bottleneck = nn.Sequential(
            nn.Conv2d(encoder_channels, latent_dim, kernel_size=1, bias=False),
            nn.BatchNorm2d(latent_dim), nn.ReLU(inplace=True),
        )
        self.decoder = ConvDecoder(latent_dim, feature_size)
        self.classifier = nn.Sequential(
            nn.AdaptiveAvgPool2d(1), nn.Flatten(), nn.Linear(latent_dim, latent_dim // 2),
            nn.ReLU(inplace=True), nn.Dropout(dropout), nn.Linear(latent_dim // 2, num_classes),
        )

    def encode(self, images):
        return self.bottleneck(self.encoder(images)[-1])

    def forward(self, images):
        latent = self.encode(images)
        return self.classifier(latent), self.decoder(latent)


def preprocess(rgb: np.ndarray) -> torch.Tensor:
    resized = cv2.resize(rgb, (IMG_SIZE, IMG_SIZE), interpolation=cv2.INTER_LINEAR).astype(np.float32) / 255.0
    normalized = (resized - MEAN) / STD
    return torch.from_numpy(normalized.transpose(2, 0, 1).copy())


class KidneyStoneModel:
    def __init__(self, path: Path, threads: int = 8):
        torch.set_num_threads(threads)
        checkpoint = torch.load(path, map_location="cpu", weights_only=False)
        self.model = CNNAutoencoder()
        self.model.load_state_dict(checkpoint["state_dict"], strict=True)
        self.model.eval()
        self.test_metrics = checkpoint.get("test_metrics", {})
        self.source = checkpoint.get("source", "")

    @torch.no_grad()
    def predict(self, images: list[np.ndarray], batch_size: int = 16) -> np.ndarray:
        probabilities = []
        for start in range(0, len(images), batch_size):
            batch = torch.stack([preprocess(image) for image in images[start:start + batch_size]])
            logits, _ = self.model(batch)
            probabilities.extend(logits.softmax(1)[:, 1].tolist())
        return np.array(probabilities, dtype=np.float32)

    def gradcam(self, image: np.ndarray, target: int = 1) -> np.ndarray:
        """Grad-CAM pada peta laten bottleneck; hasil 0..1 seukuran citra asli."""
        captured: dict[str, torch.Tensor] = {}

        def hook(_module, _inputs, output):
            captured["activation"] = output
            output.register_hook(lambda grad: captured.__setitem__("gradient", grad))

        handle = self.model.bottleneck.register_forward_hook(hook)
        try:
            tensor = preprocess(image)[None].requires_grad_(True)
            logits, _ = self.model(tensor)
            self.model.zero_grad(set_to_none=True)
            logits[0, target].backward()
        finally:
            handle.remove()
        activation = captured["activation"][0].detach()
        gradient = captured["gradient"][0].detach()
        weights = gradient.mean(dim=(1, 2))
        cam = torch.relu((weights[:, None, None] * activation).sum(0)).numpy()
        if cam.max() > 0:
            cam = cam / cam.max()
        height, width = image.shape[:2]
        return cv2.resize(cam.astype(np.float32), (width, height), interpolation=cv2.INTER_CUBIC).clip(0, 1)


def heat_box(cam: np.ndarray, threshold: float = 0.85) -> dict | None:
    """Kotak area aktivasi tertinggi (koordinat relatif 0..1)."""
    mask = (cam >= threshold * float(cam.max())).astype(np.uint8)
    count, _labels, stats, centroids = cv2.connectedComponentsWithStats(mask, connectivity=8)
    if count <= 1:
        return None
    peak = np.unravel_index(int(np.argmax(cam)), cam.shape)
    best = int(_labels[peak]) or 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
    x, y, w, h = (int(v) for v in stats[best, :4])
    height, width = cam.shape
    pad_w, pad_h = max(4, int(w * 0.08)), max(4, int(h * 0.08))
    x0, y0 = max(0, x - pad_w), max(0, y - pad_h)
    x1, y1 = min(width, x + w + pad_w), min(height, y + h + pad_h)
    cx = float(centroids[best][0]) / width
    return {"x": x0 / width, "y": y0 / height, "w": (x1 - x0) / width, "h": (y1 - y0) / height, "cx": cx,
            "cy": float(centroids[best][1]) / height}


def side_label(cx: float) -> str:
    # Konvensi radiologis: sisi kiri layar = sisi kanan pasien.
    if cx < 0.45:
        return "Ginjal kanan (sisi kiri gambar)"
    if cx > 0.55:
        return "Ginjal kiri (sisi kanan gambar)"
    return "Area tengah (dekat garis tengah)"


def overlay(image: np.ndarray, cam: np.ndarray, alpha: float = 0.45) -> np.ndarray:
    rgb = image if image.ndim == 3 else np.stack([image] * 3, axis=-1)
    heat = cv2.applyColorMap((cam * 255).astype(np.uint8), cv2.COLORMAP_JET)
    heat = cv2.cvtColor(heat, cv2.COLOR_BGR2RGB)
    return (rgb.astype(np.float32) * (1 - alpha) + heat.astype(np.float32) * alpha).clip(0, 255).astype(np.uint8)


def gradcam_overlay_png(image: np.ndarray, cam: np.ndarray) -> bytes:
    ok, encoded = cv2.imencode(".png", cv2.cvtColor(overlay(image, cam), cv2.COLOR_RGB2BGR))
    if not ok:
        raise RuntimeError("Gagal menyimpan heatmap")
    return encoded.tobytes()
