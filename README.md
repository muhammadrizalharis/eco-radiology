<p align="center">
  <img src="docs/assets/hero.svg" width="100%" alt="ECO-RADIOLOGY, platform radiologi berbantuan AI">
</p>

<p align="center"><b>Unggah CT/MRI, pasien membawa kode QR, dan rumah sakit rujukan langsung melihat citra, hasil AI, serta diagnosanya.</b></p>

<p align="center">
  <a href="../../actions/workflows/uji.yml"><img src="../../actions/workflows/uji.yml/badge.svg" alt="Uji otomatis"></a>
  <img src="https://img.shields.io/badge/Python-3.11-3776AB?logo=python&logoColor=white" alt="Python 3.11">
  <img src="https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white" alt="FastAPI">
  <img src="https://img.shields.io/badge/PostgreSQL-16-4169E1?logo=postgresql&logoColor=white" alt="PostgreSQL 16">
  <img src="https://img.shields.io/badge/PyTorch-EE4C2C?logo=pytorch&logoColor=white" alt="PyTorch">
  <img src="https://img.shields.io/badge/Docker-2496ED?logo=docker&logoColor=white" alt="Docker">
  <img src="https://img.shields.io/badge/Lisensi-Apache%202.0-0b5560" alt="Lisensi Apache 2.0">
</p>

<p align="center">
  <a href="#cara-kerja">Cara kerja</a> ·
  <a href="#tampilan">Tampilan</a> ·
  <a href="#fitur">Fitur</a> ·
  <a href="#model-ai">Model AI</a> ·
  <a href="#dokumentasi">Dokumentasi</a>
</p>

> **In English.** ECO-RADIOLOGY is a web platform for inter-hospital CT/MRI referral. A hospital uploads a study, deep learning
> models draft a finding that a radiologist verifies, and the patient receives a QR code. The receiving hospital scans the code
> to open the images, the AI output, and the diagnosis. Every access is recorded. The interface is in Indonesian.

## Cara kerja

<p align="center">
  <img src="docs/assets/alur.svg" width="100%" alt="Alur: RS asal mengunggah, AI menganalisis, dokter memverifikasi, pasien membawa QR, RS rujukan memindai">
</p>

1. **RS asal** mengunggah CT/MRI: DICOM, ZIP, NIfTI, JPG/PNG, PDF, atau foto layar dari kamera HP.
2. **AI** menyebut kemungkinan penyakit beserta saran kode ICD-10 dan menulis draf laporan.
3. **Dokter radiologi** memeriksa citra dan draf, lalu menetapkan diagnosa.
4. **Pasien** mendapat kartu berisi kode QR, dicetak atau dikirim lewat WhatsApp.
5. **RS rujukan** memindai kode dan langsung melihat citra, hasil AI, dan diagnosa. Setiap akses tercatat.

<p align="center">
  <img src="docs/assets/kartu-qr.svg" width="100%" alt="Animasi: kartu pasien dengan kode QR dipindai, lalu RS rujukan melihat citra CT dan akses tercatat">
</p>

## Tampilan

<p align="center">
  <img src="docs/assets/demo.gif" width="100%" alt="Tur singkat: dasbor, diagnosa, kartu pasien, rujukan, pindai kode, direktori, pendaftaran, verifikasi">
</p>

<details>
<summary><b>Tangkapan layar</b></summary>
<br>

| Diagnosa dengan AI | Kartu pasien |
|---|---|
| <img src="docs/assets/layar-diagnosa.png" alt="Halaman diagnosa: citra CT, hasil model, dan diagnosa dokter"> | <img src="docs/assets/layar-kartu-pasien.png" alt="Profil pasien dengan kode QR dan barcode"> |

| Pendaftaran fasilitas | Verifikasi oleh Super Admin |
|---|---|
| <img src="docs/assets/layar-pendaftaran.png" alt="Formulir pendaftaran dengan kode Kemenkes, perizinan, dan akreditasi"> | <img src="docs/assets/layar-verifikasi.png" alt="Halaman verifikasi dengan pemeriksaan otomatis dan tautan ke RS Online"> |

<p align="center">
  <img src="docs/assets/ponsel.png" width="78%" alt="Tampilan di ponsel: dasbor, diagnosa, dan daftar pasien">
</p>

</details>

<sub>Semua nama, nomor, dan kode pada gambar adalah data demo rekaan. Citra CT berasal dari dataset terbuka.</sub>

## Fitur

<table>
<tr>
<td valign="top" width="33%">

**🩻 Pencitraan dan diagnosa**

- Unggah DICOM, ZIP, NIfTI, gambar, PDF, atau foto kamera
- Penampil: gulir slice, cine, window/level HU, ukur mm, peta sorotan, kotak bantu deteksi lesi
- Hasil AI dengan saran ICD-10 dan tingkat keyakinan
- Diagnosa dokter dan laporan siap cetak

</td>
<td valign="top" width="33%">

**🔁 Rujukan dan akses**

- Kartu pasien dengan QR Code dan barcode
- Pindai lewat kamera, pemindai USB, atau ketik kode
- Rujukan keluar/masuk dengan surat rujukan ber-QR dan pemberitahuan email
- Portal pasien untuk melihat hasil sendiri

</td>
<td valign="top" width="33%">

**🔒 Keamanan dan pengelolaan**

- Verifikasi rumah sakit dan dokumen perizinan; RS uji/demo dipisahkan dari RS sungguhan dan statistik
- Persetujuan pasien dan kebijakan privasi (UU 27/2022)
- Verifikasi dua langkah, satu akun satu perangkat
- Citra terenkripsi, audit log, cadangan, pemantauan

</td>
</tr>
</table>

Tersedia sebagai situs, PWA, dan aplikasi Android, dalam bahasa Indonesia dan Inggris (tombol bahasa di bilah atas).

## Model AI

<p align="center">
  <img src="docs/assets/model.svg" width="100%" alt="Grafik akurasi per pemeriksaan untuk enam model spesialis">
</p>

**Model spesialis** (ConvNeXt, ViT, dan autoencoder) menyebut penyakit untuk enam jenis pemeriksaan. Data latih dan uji
dipisahkan per pasien atau grup, sehingga citra yang sama atau nyaris sama tidak bocor ke data uji. **Detektor lesi** (tujuh
YOLO11s, ONNX Runtime di CPU) menggambar kotak bantu deteksi pada CT kepala, MRI kepala, CT thorax, dan CT ginjal/abdomen.
**MedGemma** (lewat Ollama) menulis draf narasi untuk semua CT dan MRI, tetapi tidak menentukan label penyakit.

<details>
<summary><b>Rincian per pemeriksaan</b></summary>
<br>

| Pemeriksaan | Penyakit yang dikenali (saran ICD-10) | Akurasi per citra | Akurasi per pemeriksaan |
|---|---|---|---|
| CT kepala | Stroke hemoragik (I62.9), stroke iskemik (I63.9) | 96,3% | 97,5% |
| MRI kepala | Glioma (C71.9), meningioma (D32.0), tumor hipofisis (D35.2) | 98,8% | 99,0% |
| CT toraks | Adenokarsinoma, karsinoma sel besar, karsinoma sel skuamosa paru (C34.9) | 98,1% | 97,5% |
| CT toraks | Pneumonia COVID-19 (U07.1) | 87,0% | 87,0% |
| CT ginjal | Kista (N28.1), batu (N20.0), tumor ginjal (D41.0) | 93,1% | 97,4% |
| CT ginjal | Batu ginjal (N20.0) | 98,6% | 98,5% |

Pemeriksaan di luar enam jenis ini tetap bisa diunggah dan dirujuk, dengan draf umum berlabel "belum divalidasi".

| Bantu deteksi lesi | Detektor (dataset) | mAP50 uji |
|---|---|---|
| CT kepala | Perdarahan intrakranial lima subtipe (BHSD); infark iskemik akut (AISD) | 0,344; 0,346 |
| MRI kepala | Glioma, meningioma, tumor hipofisis (Figshare) | 0,880 |
| CT toraks | Nodul paru (LIDC-IDRI); lesi pneumonia COVID-19 (COVID-19-CT-Seg) | 0,705; 0,599 |
| CT ginjal/abdomen | Tumor dan kista ginjal (KiTS23); batu ginjal (KSSD2025, bukan uji independen) | 0,451; 0,952 |

</details>

> [!IMPORTANT]
> Semua keluaran AI berstatus **draf** dan hanya dokter yang dapat menetapkan diagnosa. Platform ini alat bantu skrining dan
> rujukan, bukan alat kesehatan terdaftar. Model dilatih pada dataset terbuka dan jauh kurang andal pada foto layar dari kamera
> HP. Rinciannya di [docs/KETERBATASAN.md](docs/KETERBATASAN.md).

## Dokumentasi

| Dokumen | Isi |
|---|---|
| [Panduan pengguna](docs/PANDUAN.md) | Langkah demi langkah untuk rumah sakit |
| [Pemasangan dan teknis](docs/PEMASANGAN.md) | Arsitektur, memulai, konfigurasi `.env`, HTTPS, Android, keamanan, pengujian |
| [Operasional](docs/OPERASIONAL.md) | Enkripsi penyimpanan, worker, Ollama, pemantauan |
| [Cadangan](docs/CADANGAN.md) | Cadangan terenkripsi dan pemulihan |
| [Keterbatasan](docs/KETERBATASAN.md) | Batas teknis dan klinis yang perlu diketahui |
| [Kebijakan keamanan](SECURITY.md) | Cara melaporkan celah keamanan |

## Data dan atribusi

Model spesialis dilatih pada tujuh dataset terbuka (ginjal, otak, paru) dan detektor lesi pada tujuh dataset terbuka lain
(BHSD, AISD, Figshare tumor otak, LIDC-IDRI, COVID-19-CT-Seg, KiTS23, KSSD2025); bobotnya tersedia di GitHub Release dan tunduk pada ketentuan
masing-masing dataset. Citra contoh di `samples/` berasal dari dataset CT batu ginjal oleh Abdalla dkk. (CC BY 4.0,
[rincian](samples/SUMBER.md)). Daftar wilayah dari Badan Pusat Statistik. Ikon [Lucide](https://lucide.dev) (ISC), huruf
[Inter](https://rsms.me/inter/) (SIL OFL 1.1), pembaca kode [ZXing](https://github.com/zxing-js/library) (Apache 2.0).
MedGemma adalah model Google yang tunduk pada ketentuan pemakaiannya sendiri.

## Lisensi

Kode berlisensi [Apache License 2.0](LICENSE); karya pihak lain tercantum di [NOTICE](NOTICE). Bobot model tidak termasuk.
Dikembangkan sebagai bagian dari penelitian di Universitas Muhammadiyah Makassar; cara mengutip akan ditambahkan setelah
naskahnya terbit.
