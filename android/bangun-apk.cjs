#!/usr/bin/env node
/*
 * Membangun aplikasi Android (Trusted Web Activity) untuk satu pemasangan ECO-RADIOLOGY.
 * Aplikasi ini membuka situs lewat Chrome dalam mode layar penuh, jadi semua fitur web (kamera, unggah berkas,
 * berbagi ke WhatsApp) bekerja seperti di browser. APK dipasang langsung dari situs, tanpa Google Play.
 *
 * Variabel lingkungan:
 *   PUBLIC_BASE_URL                alamat HTTPS situs, mis. https://rs-anda.example
 *   ANDROID_PACKAGE                ID aplikasi, mis. id.contoh.ecoradiology (tidak boleh berubah setelah dirilis)
 *   ANDROID_KEYSTORE               berkas kunci tanda tangan (PKCS12); simpan di luar repo dan buat cadangannya
 *   ANDROID_KEYSTORE_PASSWORD_FILE berkas berisi kata sandi kunci (dibaca dari berkas agar tidak muncul di daftar proses)
 *   ANDROID_KEY_ALIAS              (opsional) nama kunci, bawaan "eco-radiology"
 *   ANDROID_VERSION_NAME / ANDROID_VERSION_CODE  (opsional) versi, bawaan 1.0.0 / 1; kode harus naik setiap rilis
 *   JAVA_HOME (JDK 17) dan ANDROID_HOME (Android SDK)
 *
 * Keluaran: ../unduhan/eco-radiology.apk dan ../unduhan/android.json (versi, ukuran, SHA-256, sidik jari sertifikat).
 */
const fs = require('fs');
const path = require('path');
const crypto = require('crypto');
const {execFileSync} = require('child_process');
const {TwaManifest, TwaGenerator, Config, JdkHelper, AndroidSdkTools, GradleWrapper, ConsoleLog} = require('@bubblewrap/core');

function need(name) {
  const value = process.env[name];
  if (!value) {
    console.error(`Variabel ${name} belum diisi.`);
    process.exit(2);
  }
  return value;
}

(async () => {
  const base = new URL(need('PUBLIC_BASE_URL'));
  if (base.protocol !== 'https:') {
    console.error('PUBLIC_BASE_URL harus HTTPS: aplikasi Android hanya bisa memverifikasi situs HTTPS.');
    process.exit(2);
  }
  const packageId = need('ANDROID_PACKAGE');
  const keystore = path.resolve(need('ANDROID_KEYSTORE'));
  const passFile = path.resolve(need('ANDROID_KEYSTORE_PASSWORD_FILE'));
  const alias = process.env.ANDROID_KEY_ALIAS || 'eco-radiology';
  const versionName = process.env.ANDROID_VERSION_NAME || '1.0.0';
  const versionCode = parseInt(process.env.ANDROID_VERSION_CODE || '1', 10);
  const work = path.resolve(process.env.ANDROID_BUILD_DIR || path.join(__dirname, 'build'));
  const out = path.resolve(process.env.ANDROID_OUT_DIR || path.join(__dirname, '..', 'unduhan'));
  const javaHome = need('JAVA_HOME');
  const androidHome = need('ANDROID_HOME');
  const log = new ConsoleLog('bangun-apk');

  const twa = await TwaManifest.fromWebManifest(new URL('/manifest.webmanifest', base).toString());
  Object.assign(twa, {
    packageId, host: base.host, appVersionName: versionName, appVersionCode: versionCode,
    signingKey: {path: keystore, alias}, fallbackType: 'customtabs', enableNotifications: false,
    enableSiteSettingsShortcut: true, generatorApp: 'eco-radiology',
    // Pustaka Trusted Web Activity (androidbrowserhelper 2.8) membutuhkan Android 7.0 (API 24) ke atas
    minSdkVersion: Math.max(twa.minSdkVersion || 0, 24),
  });
  fs.rmSync(work, {recursive: true, force: true});
  fs.mkdirSync(work, {recursive: true});
  fs.mkdirSync(out, {recursive: true});
  await twa.saveToFile(path.join(work, 'twa-manifest.json'));
  await new TwaGenerator().createTwaProject(work, twa, log);

  const config = new Config(javaHome, androidHome);
  const jdk = new JdkHelper(process, config);
  const sdk = await AndroidSdkTools.create(process, config, jdk, log);
  if (!(await sdk.checkBuildTools())) await sdk.installBuildTools();
  await new GradleWrapper(process, sdk, work).assembleRelease();

  const unsigned = path.join(work, 'app', 'build', 'outputs', 'apk', 'release', 'app-release-unsigned.apk');
  const aligned = path.join(work, 'app-release-aligned.apk');
  const signed = path.join(out, 'eco-radiology.apk');
  fs.rmSync(aligned, {force: true});
  await sdk.zipalign(unsigned, aligned);

  const buildTools = path.join(androidHome, 'build-tools');
  const latest = fs.readdirSync(buildTools).sort((a, b) => a.localeCompare(b, undefined, {numeric: true})).pop();
  const apksigner = path.join(buildTools, latest, 'apksigner');
  const env = {...process.env, JAVA_HOME: javaHome, PATH: `${path.join(javaHome, 'bin')}${path.delimiter}${process.env.PATH}`};
  // Kunci PKCS12 memakai satu kata sandi; tanpa --key-pass, apksigner memakai kata sandi keystore untuk kuncinya
  execFileSync(apksigner, ['sign', '--ks', keystore, '--ks-key-alias', alias, '--ks-pass', `file:${passFile}`,
    '--out', signed, aligned], {env, stdio: 'inherit'});
  const certs = execFileSync(apksigner, ['verify', '--print-certs', signed], {env}).toString();
  const digest = /certificate SHA-256 digest: ([0-9a-f]{64})/i.exec(certs);
  if (!digest) throw new Error('Sidik jari sertifikat tidak terbaca dari APK.');
  const fingerprint = digest[1].toUpperCase().match(/../g).join(':');

  const apk = fs.readFileSync(signed);
  const info = {
    package: packageId, host: base.host, version_name: versionName, version_code: versionCode,
    size_bytes: apk.length, sha256: crypto.createHash('sha256').update(apk).digest('hex'),
    cert_sha256: fingerprint, built_at: new Date().toISOString(),
  };
  fs.writeFileSync(path.join(out, 'android.json'), JSON.stringify(info, null, 2) + '\n');
  fs.rmSync(path.join(out, 'eco-radiology.apk.idsig'), {force: true});
  console.log(`\nAPK: ${signed} (${(apk.length / 1048576).toFixed(2)} MB)`);
  console.log(`Paket: ${packageId} · sidik jari sertifikat: ${fingerprint}`);
  console.log('Keterangan APK ditulis ke android.json di folder yang sama. Bangun ulang layanan web agar halaman /android,');
  console.log('unduhan APK, dan /.well-known/assetlinks.json memakai berkas baru:  docker compose up -d --build app');
})().catch((error) => {
  console.error(error);
  process.exit(1);
});
