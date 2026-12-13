# Logging aplikasi terpusat

- [x] Tambahkan Loki single-binary, Grafana dengan Keycloak SSO, datasource, dan dashboard log.
- [x] Tambahkan ingress HTTPS terpisah untuk UI dan ingest, serta agen Alloy opt-in per host.
- [x] Dokumentasikan onboarding JS, PHP, dan Go, deployment, pemeriksaan akses, serta rollback.
- [x] Verifikasi digest resmi image, konfigurasi Compose, JSON dashboard, dan pengecualian secret runtime dari Git.
- [x] Validasi konfigurasi dengan binary Loki, Alloy, dan Caddy. Caddy lolos dengan direktori ingress kosong maupun terisi.
- [x] Verifikasi pipeline pada satu Docker host lokal. Marker JS, PHP, dan Go masuk. Service yang tidak ikut tetap absen. Restart Alloy tidak menggandakan marker. Marker yang dibuat saat ingest terputus muncul setelah koneksi pulih. Caddy menolak kredensial salah, endpoint query, metode GET pada endpoint push, dan body di atas 4 MiB.
- [x] Verifikasi datasource dan dashboard Grafana serta penolakan pencarian anonim. Uji OIDC dengan Keycloak 26.8.1 di loopback menggunakan realm sintetis. Admin dan Viewer bisa membuka dashboard, sedangkan pengguna tanpa client role ditolak.
- [ ] Jalankan penerimaan lintas dua host dan ulangi pemeriksaan login pada realm produksi melalui HTTPS.
- [ ] Verifikasi DNS, akses admin realm, kapasitas taurus, dan retensi sebelum memperluas pilot.

## Deploy lewat GitHub Actions

- [x] Tambahkan workflow deploy logging dan dokumentasikan input logging-production.
- [x] Validasi sintaks YAML dan Bash serta Compose. Fixture lokal memeriksa preflight Caddy, staging secret, deploy ulang, rollback deploy pertama dan update gagal, serta input kredensial yang salah.
- [ ] Jalankan workflow pada logging-production setelah environment dan prasyarat host siap.

## Konfigurasi deploy bersama

- [x] Pindahkan input SSH dan base path workflow mail dan logging ke DEPLOY_* level repo dan dokumentasikan migrasi.
- [x] Verifikasi mapping workflow, target subdirektori mail, dan input logging dengan fixture transport lokal.

## PR workflow deploy

- [x] Cocokkan nama secret OAuth Roundcube dengan environment mail-production dan verifikasi kontrak workflow.
- [ ] Buka draft PR ke main berisi perubahan mail dan logging.
