# Panduan pengguna untuk rumah sakit

Panduan ini untuk staf rumah sakit yang memakai ECO-RADIOLOGY: admin RS, dokter atau radiolog, dan petugas atau radiografer. Isinya mengikuti urutan kerja sehari-hari, dari mendaftarkan rumah sakit sampai menerima pasien rujukan.

Hasil model di platform ini adalah **draf untuk dibaca dokter**, bukan diagnosis. Batas-batasnya ada di [KETERBATASAN.md](KETERBATASAN.md) dan perlu dibaca sebelum platform dipakai untuk pasien.

## Alur singkat

1. Rumah sakit mendaftar dan diverifikasi admin platform.
2. Admin RS menambahkan akun dokter dan petugas.
3. Petugas mendaftarkan pasien dan mengunggah CT atau MRI.
4. Model menganalisis citra; dokter membaca dan menyimpan diagnosanya.
5. Pasien menerima kartu berisi QR Code dan barcode.
6. Bila pasien dirujuk, rumah sakit tujuan memindai kartu itu dan langsung melihat citra, hasil model, dan diagnosa dokter.

## Peran dan hak akses

| Yang dilakukan | Admin RS | Dokter / Radiolog | Petugas / Radiografer |
|---|:---:|:---:|:---:|
| Mendaftarkan pasien, mengunggah citra, melihat hasil | ✓ | ✓ | ✓ |
| Mencetak kartu pasien, memindai kartu, membuat rujukan | ✓ | ✓ | ✓ |
| Menyimpan diagnosa dokter | – | ✓ | – |
| Menghapus pemeriksaan yang belum berdiagnosa | ✓ | ✓ | – |
| Mengganti barcode pasien | ✓ | ✓ | – |
| Mengelola pengguna dan profil rumah sakit | ✓ | – | – |

Satu akun hanya bisa aktif di satu perangkat. Bila akun masih terbuka di perangkat lain, keluar dulu dari perangkat itu. Bila perangkatnya tidak bisa dijangkau, sesi berakhir sendiri setelah beberapa menit tanpa aktivitas, atau admin RS bisa mengakhirinya dari **Pengaturan → Pengguna**.

## 1. Mendaftarkan rumah sakit

Buka halaman masuk, lalu pilih **Daftarkan Rumah Sakit**. Siapkan data berikut sebelum mengisi:

| Bagian | Yang diisi |
|---|---|
| Identitas | Nama resmi, jenis fasilitas, Kode RS Kemenkes (7 digit), jenis pelayanan, kelas, kepemilikan |
| Perizinan | Nomor izin operasional. NIB (13 digit) wajib untuk fasilitas non-pemerintah |
| Akreditasi | Status; bila terakreditasi: lembaga, tingkat, nomor sertifikat, dan masa berlaku |
| Alamat | Jalan, kelurahan, kecamatan, kabupaten/kota, provinsi, kode pos |
| Kontak | Telepon dan email fasilitas, nama pimpinan |
| Penanggung jawab akun | Nama, jabatan, nomor telepon |
| Akun admin | Email untuk masuk dan kata sandi (minimal 8 karakter, gabungan huruf dan angka) |
| Dokumen pendukung | Pindaian atau foto izin operasional (wajib) dan sertifikat akreditasi (wajib bila terakreditasi). PDF, JPG, atau PNG, masing-masing maksimal 5 MB |

Dokumen hanya dapat dibuka admin platform dan admin RS Anda. Bila izin atau sertifikat diperpanjang, unggah versi barunya di **Pengaturan → Profil Rumah Sakit → Dokumen izin dan akreditasi**. Fasilitas yang mendaftar sebelum fitur ini ada dapat mengunggahnya di tempat yang sama.

Setelah formulir terkirim, admin platform memeriksa datanya. Selama menunggu, akun belum bisa dipakai masuk.

Setelah disetujui, nama, jenis, Kode RS, dan kepemilikan terkunci. Bila ada yang perlu diubah, hubungi admin platform. Data lain bisa diubah admin RS di **Pengaturan**.

## 2. Menambahkan pengguna

Hanya admin RS yang bisa melakukan ini.

1. Buka **Pengaturan → Pengguna**.
2. Isi nama, email, peran, dan kata sandi awal.
3. Sampaikan kata sandi awal itu langsung kepada orangnya, lalu minta ia menggantinya di **Pengaturan → Akun Saya**.

Dari halaman yang sama, admin RS bisa mengatur ulang kata sandi, menonaktifkan akun, dan mengakhiri sesi pengguna.

**Lupa kata sandi.** Bila pengelola platform sudah mengatur server email, halaman masuk menampilkan tautan **Lupa kata sandi?**. Masukkan email akun; tautan reset dikirim ke email itu, berlaku 30 menit, dan hanya bisa dipakai sekali. Bila tautan itu tidak muncul, platform belum bisa mengirim email, jadi minta admin RS mengatur ulang kata sandi Anda.

**Verifikasi dua langkah.** Setiap pengguna dapat mengaktifkannya di **Pengaturan → Akun Saya → Verifikasi dua langkah**:

1. Pilih **Aktifkan**, lalu pindai QR Code dengan aplikasi autentikator di HP (Google Authenticator, Microsoft Authenticator, Aegis, atau sejenisnya).
2. Masukkan kode 6 digit yang muncul di aplikasi.
3. Simpan 10 kode pemulihan yang ditampilkan. Kode ini hanya ditampilkan sekali; setiap kode hanya bisa dipakai sekali bila HP tidak tersedia.

Setelah aktif, setiap kali masuk Anda diminta kode dari aplikasi setelah kata sandi. Untuk mematikannya, masukkan kata sandi dan kode. Bila HP hilang dan kode pemulihan habis, kirim email ke alamat bantuan yang tertera di halaman masuk (dari email akun Anda) agar pengelola mereset verifikasi dua langkah akun Anda setelah dikonfirmasi ke rumah sakit Anda.

## 3. Mendaftarkan pasien

1. Buka **Daftar Pasien → Daftarkan pasien**.
2. Isi nama lengkap, tanggal lahir, dan jenis kelamin. NIK, telepon, alamat, dan nomor rekam medis rumah sakit boleh dikosongkan.
3. Centang **Pasien/wali telah memberikan persetujuan**, pilih siapa yang memberi persetujuan (pasien atau wali, dengan nama wali), caranya (lisan atau tertulis), dan nama petugas yang memintanya. Jelaskan dulu isi [kebijakan privasi](/kebijakan-privasi) kepada pasien atau walinya.
4. Simpan.

Persetujuan tampil di halaman pasien dan tercatat di audit log. Pasien yang terdaftar sebelum persetujuan wajib dicatat diberi peringatan di halaman pasien; kartu pasien, QR Code, kiriman WhatsApp, dan rujukan baru untuk pasien itu baru bisa dibuat setelah persetujuannya dicatat lewat formulir di halaman yang sama.

Pastikan **tanggal lahir** benar. Pasien memakainya untuk membuka hasilnya sendiri.

Bila pasien sudah pernah diperiksa di rumah sakit lain yang memakai platform ini, jangan didaftarkan ulang. Pindai kartunya (bagian 9) agar riwayatnya menyatu.

## 4. Mengunggah CT atau MRI

Buka **Diagnosa with AI**.

1. Pilih **CT Scan** atau **MRI**.
2. Masukkan berkas dengan salah satu cara:
   - seret berkas ke kotak unggah atau tekan **Pilih File**;
   - pilih satu folder DICOM;
   - tekan **Ambil Foto Real-time** untuk memotret dengan kamera.
3. Pilih **Jenis Pemeriksaan**. Pilihan bertanda "draf AI umum" tidak punya model khusus.
4. Pilih **Mode Analisis**. "Deteksi Penyakit" menjalankan model spesialis dan menyusun draf laporan. "Deskripsi Temuan" hanya menyusun draf laporan.
5. Pilih pasien. Bila pasien belum ditentukan, pilih "Analisis cepat" dan kaitkan ke pasien nanti dari halaman hasil.
6. Isi tanggal pemeriksaan, kontras, dan info klinis bila ada.
7. Tekan **Mulai Analisis**.

Format yang diterima: DICOM, NIfTI, JPG, PNG, dan ZIP berisi berkas-berkas itu.

Yang perlu diketahui:

- **Utamakan berkas DICOM asli dari alat.** Foto layar dengan kamera HP jauh kurang andal. Pada 430 foto layar CT kepala dari satu rumah sakit, model stroke hanya menandai 53,7% foto berlabel stroke. Hasil dari foto kamera diberi kotak peringatan dan lencana "Belum tervalidasi".
- **Jumlah potongan.** Paling banyak 600 potongan disimpan per pemeriksaan, dan paling banyak 256 yang dianalisis model. Bila lebih, potongan diambil merata.
- **Antrean.** Analisis berjalan satu per satu. Bila ada pemeriksaan lain yang sedang diproses, halaman menampilkan posisi antrean.

## 5. Membaca hasil model

Halaman hasil menampilkan citra, hasil model, dan formulir diagnosa dokter.

| Bagian | Isinya | Cara membacanya |
|---|---|---|
| Hasil model spesialis | Penyakit yang paling mungkin, tingkat keyakinan, dan potongan yang paling mencurigakan | Hanya ada untuk CT kepala (stroke), MRI kepala (tumor otak), CT thorax (kanker paru, pneumonia COVID-19), dan CT ginjal (kista, batu, tumor) |
| Bantu deteksi lesi (YOLO) | Kotak hijau pada citra beserta nama temuan, tingkat keyakinan, dan nomor slice; daftar kotak terkuat di bawah hasil model | Bantu deteksi, bukan diagnosis. Ada untuk CT kepala (perdarahan lima subtipe, infark akut), MRI kepala (glioma, meningioma, tumor hipofisis), CT thorax (nodul paru, lesi COVID-19), dan CT ginjal/abdomen (tumor, kista, batu). Klik nomor slice untuk melompat ke kotaknya. Kotak bisa salah tempat dan lesi bisa terlewat, terutama perdarahan epidural dan subaraknoid, infark akut, dan kista ginjal. Tidak ada kotak bukan berarti normal |
| Heatmap | Daerah yang paling memengaruhi keputusan model | Bukan penanda lokasi lesi. Pada pengujian, heatmap tepat mengenai lesi paling banyak pada 37,4% potongan (kotak detektor lesi: 91,6% pada data tumor otak). CT thorax tidak punya heatmap. Bila detektor lesi tidak tersedia, penampil menggambar kotak merah dari heatmap sebagai gantinya |
| Draf laporan | Temuan, kesan, dan rekomendasi yang disusun MedGemma | Bisa keliru. Untuk jenis pemeriksaan tanpa model spesialis, hanya draf ini yang tersedia |

Sensitivitas model tidak sama untuk semua penyakit. Yang terendah pada data uji: tumor ginjal 67,1%, pneumonia COVID-19 72,7%, dan stroke iskemik 85,9%. Hasil "normal" dari model tidak menyingkirkan penyakit.

### Penampil citra

Penampil di halaman hasil dan di halaman rujukan sama. Ia membantu telaah cepat, tetapi bukan penampil diagnostik
bersertifikat. Bacaan akhir tetap memakai PACS atau workstation rumah sakit bila tersedia.

| Untuk | Di komputer | Di HP |
|---|---|---|
| Pindah slice | Roda tetikus, ↑ ↓, PgUp/PgDn (10 slice), Home/End, atau penggeser di bawah citra | Usap naik/turun dengan alat **Gulir** (bawaan di HP), atau penggeser |
| Cine | Tombol putar atau spasi; pilih 5–30 fps | Tombol putar |
| Perbesar dan geser | Ctrl + roda, tombol + dan −, seret dengan alat **Geser** (bawaan di komputer) atau tombol tengah; klik ganda menyesuaikan layar, tombol 0 mengembalikan tampilan | Cubit dua jari untuk perbesar dan geser; ketuk ganda untuk menyesuaikan layar |
| Window/level | Seret klik kanan, atau alat **W/L**: geser kiri–kanan mengubah lebar (W), naik–turun mengubah level (L). Atau pilih preset | Alat **W/L** lalu seret satu jari, atau pilih preset |
| Ukur jarak | Alat **Ukur**, lalu seret dari titik ke titik | Sama |
| Nilai HU | Alat **Nilai piksel**, lalu klik atau seret | Sama |
| Putar, balik, balik warna | Tombol pada bilah alat, atau tombol R, H, V, I | Tombol pada bilah alat |
| Layar penuh | Tombol layar penuh atau F; Esc untuk keluar | Tombol layar penuh |

Preset window untuk CT: Otak 40/80, Subdural 75/215, Stroke 32/8 dan 40/40, Tulang 500/2000, Paru −600/1500,
Abdomen/jaringan lunak 40/400, Mediastinum 50/350 (L/W dalam HU).

- Window/level dalam HU, ukur dalam mm, dan nilai HU hanya tersedia untuk **seri DICOM** yang diunggah setelah
  pembaruan penampil. Untuk foto, JPG/PNG, dan pemeriksaan lama, penampil menampilkan "Pratinjau 8-bit" dan pengaturannya
  menjadi kecerahan dan kontras.
- Bila jarak piksel tidak tercatat di berkas, hasil ukur ditulis dalam **px**, bukan mm.
- Keterangan di sudut citra memuat modalitas, deskripsi seri, nomor dan lokasi slice, tebal slice, dan window. Nama dan
  nomor pasien dari berkas DICOM tidak ditampilkan. Tombol **i** menyembunyikan keterangan.
- Kotak hijau bertuliskan nama temuan dan persen keyakinan adalah **bantu deteksi lesi**; gambar mini slice yang berkotak
  diberi bingkai hijau. Detektor hanya memeriksa sebagian slice (paling banyak 48, diambil berselang plus slice yang paling
  dicurigai) pada seri panjang. Untuk JPG/PNG/foto, hasilnya ditandai "perkiraan" karena window CT asli tidak tersedia.
- Bila ada heatmap model, tombol heatmap memunculkan pilihan **Tumpang** atau **Berdampingan** dan pengatur opasitas.
- Ukuran yang digambar tidak disimpan; hilang saat halaman ditutup.

## 6. Menyimpan diagnosa dokter

Hanya akun dokter yang bisa menyimpan diagnosa.

1. Buka pemeriksaan dari **Diagnosa with AI** atau dari halaman pasien.
2. Isi **Diagnosa kerja**, **Kode ICD-10**, **Temuan**, **Kesan** (wajib), dan **Rekomendasi**.
3. Pada **Kesesuaian dengan AI**, pilih "Sesuai", "Sebagian sesuai", atau "Tidak sesuai".
4. Simpan.

Pemeriksaan yang sudah berdiagnosa menjadi bagian rekam medis dan tidak bisa dihapus. Laporan siap cetak ada di tombol **Download Laporan** pada halaman pemeriksaan.

## 7. Kartu pasien

Buka halaman pasien, lalu tab **Berbagi Data (QR Code)**.

- **Cetak Kartu Pasien** membuka kartu siap cetak berisi QR Code, barcode, dan kode `ECO-XXXX-XXXX`.
- **Unduh gambar kartu** menyimpan kartu sebagai gambar.
- **Kirim via WhatsApp** membuka WhatsApp dengan pesan untuk nomor pasien. Pesannya berisi ID pasien, kode ECO, dan tautan untuk melihat hasil.

Bila kartu hilang atau kodenya tersebar, admin RS atau dokter di rumah sakit yang mendaftarkan pasien bisa membuat barcode baru di tab yang sama. Kartu lama langsung tidak berlaku, jadi cetak ulang kartunya.

### Yang dilihat pasien

Pasien memindai QR Code dengan kamera HP, lalu memasukkan tanggal lahirnya. Ia melihat citra dan diagnosa dokter. Hasil model tidak ditampilkan kepada pasien. Bila dokter belum membaca, yang tampil adalah keterangan bahwa hasil belum dibacakan. Akses pasien berlaku 30 menit, dan lima kali salah memasukkan tanggal lahir menutup percobaan selama 15 menit.

## 8. Merujuk pasien

1. Buka halaman pasien, lalu tekan **Buat rujukan**.
2. Pilih rumah sakit tujuan dan urgensi (Biasa, Segera, atau Darurat).
3. Isi alasan rujukan dan ringkasan klinis.
4. Centang pemeriksaan yang menjadi lampiran utama, lalu tekan **Kirim Rujukan**.

Rumah sakit tujuan langsung mendapat akses ke seluruh rekam pencitraan pasien itu, bukan hanya pemeriksaan yang dicentang. Surat rujukan siap cetak ada di halaman rujukan.

## 9. Menerima pasien rujukan

Ada dua cara membuka rekam pencitraan pasien dari rumah sakit lain.

**Dari kartu pasien.** Buka menu profil di kanan atas, pilih **Pindai QR pasien**, lalu:

- arahkan kamera ke QR Code atau barcode; atau
- pakai pemindai barcode USB; atau
- ketik kode `ECO-XXXX-XXXX` yang tertulis di kartu.

**Dari rujukan masuk.** Buka menu profil, pilih **Rujukan**, lalu buka rujukannya. Tekan **Terima** atau **Tolak**, dan **Tandai Selesai** setelah pasien ditangani.

Setelah akses terbuka, pasien muncul di **Daftar Pasien** rumah sakit Anda beserta seluruh riwayat pemeriksaannya. Setiap pemindaian dan setiap pembukaan pemeriksaan tercatat di audit log.

## 10. Aplikasi Android

Buka `/android` di alamat platform dari HP, unduh berkas APK, lalu pasang. Android akan meminta izin memasang aplikasi dari peramban; izinkan untuk peramban yang dipakai mengunduh. Aplikasi ini membuka platform yang sama dengan akun yang sama.

## Bila ada masalah

| Yang tampil | Penyebab | Yang dilakukan |
|---|---|---|
| "Rumah sakit Anda masih menunggu verifikasi" | Pendaftaran belum disetujui | Tunggu, atau hubungi admin platform |
| "Akun ini sedang digunakan di perangkat lain" | Akun masih terbuka di perangkat lain | Keluar dari perangkat itu, tunggu sesinya berakhir, atau minta admin RS mengakhiri sesi |
| "Terlalu banyak percobaan" | Kata sandi salah 8 kali dalam 10 menit | Tunggu 10 menit, atau minta admin RS mengatur ulang kata sandi |
| "Kode tidak cocok" saat masuk | Jam HP tidak tepat, atau kode sudah lewat | Atur jam HP ke otomatis lalu masukkan kode terbaru, atau pakai kode pemulihan |
| Tab kartu pasien terkunci | Persetujuan pasien belum dicatat | Catat persetujuan pasien/wali di halaman pasien |
| "Barcode tidak dikenali atau sudah tidak berlaku" | Kode salah ketik, atau barcode pasien sudah diganti | Periksa kodenya, atau minta kartu terbaru dari rumah sakit asal |
| Analisis lama tidak selesai | Antrean, atau pemeriksaan berisi banyak potongan | Biarkan halaman terbuka; hasil muncul sendiri |
| Hanya draf umum yang muncul | Jenis pemeriksaan tidak punya model spesialis | Lihat daftar di bagian 5 |
| Bantu deteksi lesi "dilewati" | Model spesialis tidak menemukan kelainan yang relevan untuk detektor itu (mis. normal, atau jenis kelainan lain), sehingga detektor tidak dijalankan | Telaah citra seperti biasa; admin server dapat menjalankan detektor tanpa syarat ini (`LESI_GATE=false`) |
| Kamera tidak menyala di halaman pindai | Peramban menolak kamera pada alamat tanpa HTTPS | Pakai **Foto Barcode**, pemindai USB, atau ketik kodenya |
