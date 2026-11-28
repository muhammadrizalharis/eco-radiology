"""Arsitektur model spesialis — identik dengan notebook paper 00_konfigurasi_dan_fungsi.ipynb."""
from __future__ import annotations

import timm
import torch
from torch import nn
from torch.nn import functional as F

IMG_SIZE = 224
TIMM_NAMES = {"effnet_b3": "efficientnet_b3", "resnet50": "resnet50", "densenet121": "densenet121",
              "convnext_tiny": "convnext_tiny", "vit_small": "vit_small_patch16_224"}


class CNNAutoencoder(nn.Module):
    def __init__(self, num_classes, backbone="efficientnet_b3", latent_dim=256, dropout=0.1):
        super().__init__()
        self.encoder = timm.create_model(backbone, pretrained=False, features_only=True)
        with torch.no_grad():
            final = self.encoder(torch.zeros(1, 3, IMG_SIZE, IMG_SIZE))[-1]
        channels = final.shape[1]
        self.bottleneck = nn.Sequential(nn.Conv2d(channels, latent_dim, 1, bias=False), nn.BatchNorm2d(latent_dim), nn.ReLU(inplace=True))
        # Decoder rekonstruksi hanya dipakai saat pelatihan (notebook 04); inferensi cukup encoder + klasifikasi.
        self.classifier = nn.Sequential(nn.AdaptiveAvgPool2d(1), nn.Flatten(), nn.Linear(latent_dim, latent_dim // 2),
                                        nn.ReLU(inplace=True), nn.Dropout(dropout), nn.Linear(latent_dim // 2, num_classes))

    def encode(self, x):
        return self.bottleneck(self.encoder(x)[-1])

    def forward(self, x):
        return self.classifier(self.encode(x))


def build(arch: str, num_classes: int) -> nn.Module:
    if arch == "cae":
        return CNNAutoencoder(num_classes)
    return timm.create_model(TIMM_NAMES[arch], pretrained=False, num_classes=num_classes)


def load_state(model: nn.Module, arch: str, state: dict) -> None:
    if arch == "cae":
        state = {k: v for k, v in state.items() if not k.startswith("decoder.")}
    model.load_state_dict(state, strict=True)


def cam_layer(model: nn.Module, arch: str):
    return {"cae": lambda m: m.bottleneck, "effnet_b3": lambda m: m.conv_head, "resnet50": lambda m: m.layer4,
            "densenet121": lambda m: m.features, "convnext_tiny": lambda m: m.stages[-1]}.get(arch, lambda m: None)(model)


def resize_input(x_u8: torch.Tensor) -> torch.Tensor:
    return F.interpolate(x_u8.float().div(255.0), size=(IMG_SIZE, IMG_SIZE), mode="bilinear", antialias=True, align_corners=False)
