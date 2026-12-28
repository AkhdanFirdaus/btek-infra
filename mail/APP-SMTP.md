# SMTP username/password per aplikasi Docker

Postfix di DMS menyediakan listener aplikasi **2525**, terpisah dari submission
OAuth webmail 587 dan IMAP 993. Listener memakai Cyrus SASL yang sudah ada pada
image pinned, dengan database credential sendiri. Tidak ada container tambahan
atau perubahan realm Keycloak. Password aplikasi tidak membuka mailbox.

Network `btek-mail-apps` bersifat internal; port 2525 tidak dipublikasikan ke host.
Consumer aplikasi digabung secara eksplisit ke network tersebut. DMS juga tetap
berada pada network mail; container trusted di network mail dapat menjangkau
listener dan tetap wajib memakai credential aplikasi. Roundcube tidak ikut network
aplikasi. Setiap koneksi wajib STARTTLS dengan verifikasi CA/hostname dan AUTH
PLAIN/LOGIN. Hostname koneksi sama dengan sertifikat, default `mail.bteklabs.com`.

## Deployment awal dan membuat credential

Deploy artefak mail terbaru melalui workflow mail atau salin kode terkelola sesuai
runbook deploy. Network baru memerlukan recreate DMS sekali; lakukan pada window
yang diterima karena sesi mail akan terputus. Pertahankan runtime/volume existing.

```sh
cd /opt/infra
docker compose --env-file mail/.env -f mail/compose.yaml -p btek-mail \
  up -d --force-recreate --no-deps --wait --wait-timeout 240 mailserver
```

Jika belum ada credential, listener aplikasi belum diaktifkan. Gunakan operations
config privat yang sama dengan backup (project, compose_files, env_file,
state_directory dan mail_domain harus sesuai host). CLI tidak membutuhkan koneksi
ke repository backup atau credential Keycloak. Akun operator memerlukan Docker
lokal serta akses tulis runtime config/state dan direktori secret miliknya.

```sh
umask 077
install -d -m 700 /home/deploy-apps/.secrets/mail
python3 -B mail/scripts/app-smtp.py --config /etc/btek-mail/operations.json \
  create btek-docs --sender notifications@bteklabs.com \
  --output /home/deploy-apps/.secrets/mail/btek-docs.env
python3 -B mail/scripts/app-smtp.py --config /etc/btek-mail/operations.json list
```

Pilih alamat sender yang disetujui. Siapkan mailbox atau alias **penerimaan** alamat
itu menuju penanggung jawab agar bounce/DSN dapat ditangani. Credential SMTP tidak
membuat mailbox/alias penerimaan. Postmaster/abuse tidak boleh dijadikan sender
aplikasi oleh CLI. Setiap aplikasi mendapat satu sender yang berbeda; wildcard
dan pengambilalihan sender aplikasi lain ditolak.

File output mode 600 berisi SMTP_HOST, SMTP_PORT=2525, SMTP_SECURE=false,
SMTP_USER=`app-btek-docs@bteklabs.com`, SMTP_PASS acak dan SMTP_FROM. `false` berarti
STARTTLS pada koneksi SMTP, bukan implicit TLS. Password tidak dicetak; jangan
paste file tersebut ke chat/Git/log CI. Nama `app-*` pada SASL dicadangkan untuk
identitas aplikasi; jangan provision identitas yang sama sebagai akun SSO/mailbox.

CLI create/rotate/revoke menghasilkan generasi database/maps baru, lalu sync dan
postfix reload jika DMS sedang berjalan. Jika offline, generasi diterapkan pada
startup berikutnya. Ia memakai lock operations yang sama dengan backup/restore/
deploy. Setelah kegagalan sync, simpan output credential privat dan jalankan:

```sh
python3 -B mail/scripts/app-smtp.py --config /etc/btek-mail/operations.json sync
```

## Menghubungkan btek-docs

Variabel SMTP pada btek-docs sudah tersedia. Salin enam nilai dari file privat ke
GitHub Environment aplikasi: SMTP_HOST/PORT/SECURE/USER/FROM sebagai variables,
**SMTP_PASS sebagai secret**. Konfigurasi host `.env.production` harus memakai
nilai yang sama saat deploy manual. Jangan mengganti `.env.production` seluruhnya
dengan file SMTP karena konfigurasi database/SSO/storage lain masih diperlukan.

Gabungkan contoh network berikut dengan Compose btek-docs:

```sh
docker compose --env-file .env.production -f compose.production.yaml \
  -f /opt/infra/mail/config/app-smtp/compose.btek-docs.example.yaml \
  config --quiet
docker compose --env-file .env.production -f compose.production.yaml \
  -f /opt/infra/mail/config/app-smtp/compose.btek-docs.example.yaml \
  up -d --no-deps --wait app
```

Override hanya menambahkan `app_smtp` pada service app; network default/proxy dan
alias `btek-docs-app` dipertahankan. Sertakan flag `-f` override tersebut pada
**setiap command deploy host** di workflow btek-docs, atau masukkan mapping network
yang sama ke Compose source btek-docs dan deploy perubahan itu. Jika hanya
`docker network connect` manual, deployment aplikasi berikutnya bisa melepasnya.
Source deployment aplikasi berada di repo btek-docs; contoh dan endpoint SMTP
dimiliki repo infra ini. Aplikasi lain memakai network eksternal yang sama dan
credential hasil create dengan ID/sender masing-masing. Jangan membagikan
credential btek-docs atau memasang seluruh direktori credential server pada app.

## Kebijakan pengiriman dan pengujian

Postfix memeriksa envelope MAIL FROM terhadap pemilik SASL dan sender allowlist;
unauthenticated relay, null sender serta sender aplikasi lain ditolak. Header From
harus tunggal dan sama dengan envelope. Sender/Resent-From/Resent-Sender ditolak
untuk aplikasi transactional ini. Reply-To tetap boleh dipakai untuk balasan.
Konfigurasi receive/send restriction native tetap berlaku.
Jika alamat sudah diblokir pada native send restriction (misalnya alias receive-only),
grant aplikasi tidak membatalkan blokir itu. Review policy/tujuan bounce dengan
operator; jangan menghapus restriction existing hanya agar pengujian menjadi lulus.

Pesan memakai queue, DKIM, antispam dan Redis Rspamd existing. Batasnya tetap
100 admission per rolling 60 menit **per identitas app**, ukuran total MIME 25 MiB,
dan tempfail bila Rspamd/Redis tidak tersedia. Penerima eksternal memakai delivery
Postfix existing; tidak ada whitelist jaringan luas atau open relay. Rate count
adalah admission, bukan jaminan pesan sudah delivered. Pesan yang ditolak header/
spam tidak mendapat slot baru. Application harus menangani retry 4xx/backoff.

Verifikasi dari container aplikasi: koneksi/TLS, AUTH, kirim ke penerima pilot,
DKIM pada pesan diterima, SMTP reject untuk sender yang salah dan queue sesudah
pengiriman. Gunakan suite lokal `python3 -B mail/tests/app-smtp.py` untuk negative,
limiter dan outage; jangan matikan Rspamd/Redis produksi hanya untuk rehearsal.
Healthcheck DMS memeriksa port 2525 bila generasi credential aktif. Monitor existing
meliputi health, queue, Rspamd, auth failures, disk, cert dan backup; receiver alert
harus tetap diuji sampai diterima operator.

## Rotasi, revoke, backup dan rollback

```sh
python3 -B mail/scripts/app-smtp.py --config /etc/btek-mail/operations.json \
  rotate btek-docs --output /home/deploy-apps/.secrets/mail/btek-docs-v2.env
python3 -B mail/scripts/app-smtp.py --config /etc/btek-mail/operations.json \
  revoke btek-docs
```

Rotasi mencabut password lama untuk autentikasi baru; pasang secret baru pada
aplikasi/GitHub dan recreate aplikasi. Tidak ada overlap password atau revoke
massal. Revoke menghapus akun SASL/maps aktif; aplikasi lain tidak berubah.
Koneksi yang sudah authenticated/transaction yang sudah diterima tidak dibatalkan
otomatis. Untuk containment segera, hentikan aplikasi yang kompromi; jika perlu
putus semua sesi SMTP dengan recreate DMS pada window insiden. Timeout idle
listener 60 detik bukan batas durasi total koneksi yang terus aktif.

Sumber `MAIL_CONFIG_DIR/app-smtp` hanya operator (700/600); salinan efektif Cyrus
di `/etc/postfix/app-smtp` root:postfix (750/640). **sasldb menyimpan password yang
dapat dipulihkan**, sehingga perlakukan seluruh generasi sebagai secret, bukan
hash aman untuk dibagikan. Generasi lama ditahan untuk recovery; hapus generasi
yang tidak aktif sesuai kebijakan operator sesudah tidak dibutuhkan. Jangan
mengembalikan generasi lama setelah revoke tanpa menilai credential yang aktif lagi.

Backup konsisten yang ada mencakup app-smtp bersama bind runtime, termasuk database,
registry/maps dan symlink generasi, dengan Restic terenkripsi. File credential
output untuk aplikasi berada di luar bind mail: simpan di secret manager/escrow
operator dan lakukan rotasi jika hilang. Restore memakai network aplikasi internal
baru, tanpa port host/start otomatis. Verifikasi credential dan pengiriman pada
lab sebelum memasang consumer produksi; restore snapshot lama dapat mengaktifkan
kembali password yang sebelumnya dicabut dan queue pesan yang sudah pernah dikirim.

Rollback konfigurasi hanya setelah menahan koneksi aplikasi; jalankan prosedur
checkpoint/restore mail sesuai kompatibilitas state. Menonaktifkan integrasi app
atau menghapus network consumer tidak mengubah login OAuth webmail.

Referensi: [Postfix SASL](https://www.postfix.org/SASL_README.html),
[Cyrus SASL storage/security](https://www.cyrusimap.org/sasl/sasl/sysadmin.html),
[Rspamd DKIM](https://docs.rspamd.com/tutorials/dkim_signing_guide/).
