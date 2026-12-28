# SMTP username/password untuk aplikasi Docker satu host

Permintaan: btek-docs dan aplikasi lain memakai kredensial SMTP terpisah, dapat
dirotasi/dicabut per aplikasi. Implementasi di btek-infra; aktivasi produksi oleh
operator dengan credential privat. Perubahan realm Keycloak tidak diperlukan.

- [x] Tambahkan listener Postfix aplikasi internal 2525 dengan Cyrus SASL native
  dan database terpisah; autentikasi password tidak memberi akses mailbox.
- [x] Wajibkan STARTTLS, autentikasi relay, envelope sender milik aplikasi,
  kesesuaian header From dan limiter persisten 100/rolling 60 menit per identitas.
- [x] Tambahkan network Docker internal khusus aplikasi tanpa port host dan
  contoh override btek-docs dengan konfigurasi SMTP_USER/PASS/FROM yang sesuai.
- [x] Tambahkan CLI create/rotate/revoke dengan secret file privat, input password
  tidak melalui argv/log, dan lock bersama operasi mail. Jaga credential keluar Git.
- [x] Sertakan konfigurasi/dynamic credentials pada backup konsisten, restore
  terisolasi, healthcheck, preflight deploy dan panduan rotasi/revocation.
- [x] Uji nyata pada fixture: TLS/auth, salah password, tanpa auth, sender spoof,
  header spoof, tanpa akses IMAP, isolasi jaringan, delivery/antispam/limiter,
  persistensi, rotasi/revoke dan preservasi OAuth webmail.
- [x] Dokumentasikan deploy/rollback, bootstrap credential btek-docs, alias bounce,
  secret storage, monitoring dan langkah operator produksi tanpa mencetak secret.

Credential sasldb native merupakan secret yang dapat dipulihkan; file sumber dan
salinan efektif hanya dibaca operator/Postfix, dibackup terenkripsi, dan tidak
dipasang pada container aplikasi. Aplikasi hanya menerima credential miliknya.

## Artefak dan bukti

- Konfigurasi: `mail/config/app-smtp/`, network internal pada `mail/compose.yaml`,
  hook setup/health DMS dan header guard pada Rspamd. Prefix username `app-*`
  dicadangkan untuk aplikasi; auth manusia tetap OAuth.
- CLI: `mail/scripts/app-smtp.py`; dokumentasi aktivasi/secret/rotasi/revoke,
  generasi database, consumer Compose dan workflow ada di [APP-SMTP.md](../mail/APP-SMTP.md).
- `python3 -B mail/tests/app-smtp.py`: **12 checks PASS**, suite_complete=true.
  Bukti privat `mail/runtime/app-smtp/results.json`. Actual btek-docs SMTP
  transport/Nodemailer mengirim melalui network aplikasi dengan TLS tervalidasi;
  contoh network override mempertahankan default/proxy dan alias btek-docs-app.
  Rate boundary memakai real admissions lalu mengisi sisa slot fixture Redis;
  tidak mengirim 100 mail produksi. Rspamd/Redis outage, refresh credential,
  last-account revoke, spoofing dan isolasi proxy-only diuji nyata.
- `python3 -B mail/tests/backup-restore.py`: **15 checks PASS**, termasuk auth
  aplikasi dengan credential lama pada database SASL hasil restore terenkripsi.
  Fingerprint memeriksa juga key DKIM Rspamd dan mengabaikan file lock TLS yang
  bukan key. Bukti `mail/runtime/backup-restore/backup-results.json`.
- `python3 -B mail/tests/deployment.py`: **17 tests PASS**. Render Compose,
  syntax Python/Bash dan diff checks lulus. Fixture CA/leaf memenuhi strict TLS
  pada Python image DMS; tidak menonaktifkan verifikasi sertifikat.
- Semua fixture mail dihentikan. Perubahan `logging/README.md` yang sudah ada
  sebelum task tidak disentuh. Tidak ada deploy/credential/SMTP delivery produksi.

## Aktivasi operator

- [ ] Deploy artefak mail terbaru dan recreate DMS sekali untuk network baru.
- [ ] Pilih sender serta route penerimaan bounce; create credential privat untuk
  btek-docs dan setiap aplikasi tanpa membagikan file/password di Git/chat.
- [ ] Pasang SMTP_* pada environment aplikasi/secret GitHub; sertakan override
  network pada setiap deploy btek-docs atau commit mapping network di repo aplikasi.
  Repo btek-docs dibaca untuk kompatibilitas; source repo tersebut tidak diubah.
- [ ] Terima pilot kirim/receive/bounce/DKIM eksternal, monitor dan alert nyata.
  Data konfigurasi serta file output secret harus di-escrow dan dibackup sesuai policy.
