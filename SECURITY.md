# Kebijakan keamanan

ECO-RADIOLOGY menyimpan data pencitraan pasien, jadi laporan celah keamanan sangat dihargai.

## Melaporkan celah

Laporkan secara tertutup lewat tab **Security → Report a vulnerability** di repositori ini (GitHub private vulnerability
reporting). Jangan membuka issue publik untuk celah yang belum diperbaiki.

Sertakan:

- langkah untuk mengulang masalahnya;
- versi atau commit yang diuji;
- dampak yang Anda perkirakan.

## Batasan pengujian

- Uji hanya pada instalasi Anda sendiri. Jangan menguji situs yang dijalankan pihak lain tanpa izin tertulis pemiliknya.
- Jangan mengakses, mengubah, atau menyalin data pasien sungguhan.

## Yang sudah diketahui

Kekurangan yang sudah dicatat ada di [docs/KETERBATASAN.md](docs/KETERBATASAN.md), termasuk belum adanya verifikasi dua
langkah dan pembatas percobaan login yang masih per proses.
