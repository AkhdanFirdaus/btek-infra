# Deploy, upgrade, rollback, dan rotasi (MAIL-29–30)

Ekstensi [SMTP aplikasi](APP-SMTP.md) memakai network internal `btek-mail-apps`
dan listener 2525 tanpa port host. Deployment pertama yang menambah network
merecreate DMS; berikutnya credential dikelola melalui CLI app-smtp (lock bersama
backup/deploy). Static config ikut bundle, dynamic sasldb/maps tetap pada runtime.
Checkpoint kode/env tidak menggantikan backup credential runtime. Pemulihan
snapshot/generasi lama dapat mengaktifkan kembali password yang sudah dicabut.

Deploy mail mempunyai siklus sendiri: `.github/workflows/deploy-mail.yml`, tag
`mail-v*` atau workflow_dispatch, GitHub Environment **mail-production**, dan
concurrency `production-mail` dengan cancel-in-progress false. Workflow infra
tetap environment `production`/tag `infra-v*`; mail tidak menjalankan infra, DNS,
provisioning Keycloak, atau reload Caddy. Atur branch/tag protection dan protection
rules environment sesuai kebijakan organisasi sebelum memberi akses production.

## Input GitHub dan persiapan host

Gunakan Repository Variables dan Repository Secrets `DEPLOY_*` yang sama dengan infra. Workflow menurunkan direktori mail dari `${DEPLOY_PATH}/mail`, misalnya `/opt/infra/mail`. Pastikan path runtime dan operations config pada host sesuai dengan direktori ini. [Konfigurasi deploy bersama](../README.md#konfigurasi-dan-deploy)

| Jenis | Nama pada environment `mail-production` |
| --- | --- |
| Variables mail | `MAIL_OPERATIONS_CONFIG` (contoh `/etc/btek-mail/operations.json`), `MAIL_HOSTNAME`, `MAIL_PUBLIC_IPV4`, `MAIL_POSTMASTER_ADDRESS`, `MAIL_KEYCLOAK_ISSUER`, `MAIL_CONFIG_DIR`, `MAIL_TLS_DIR`, `MAIL_JWKS_DIR` |
| Secrets mail | `MAIL_ROUNDCUBE_DES_KEY` (24 karakter ASCII, pertahankan nilai yang sudah dipakai), `ROUNDCUBE_OAUTH_CLIENT_SECRET` |

Semua input wajib terisi. Path deploy dan operations config harus absolut tanpa spasi atau metakarakter shell. Tiga path runtime
harus absolut, kanonis, ada dan terpisah dari direktori kode. Gunakan, misalnya,
`/opt/infra/mail/runtime/{config,tls,keys}`. Jangan menaruh akun/DKIM/secret aktual
di `mail/config`, `scripts`, atau direktori kode lain yang dikelola deploy.

Host Ubuntu memerlukan Python 3.10+, OpenSSL, flock, tar, Docker lokal dan Compose
yang mendukung `up --wait --wait-timeout`. Akun deploy memerlukan akses Docker dan
read/write kode, checkpoint, file env, lock operations dan lock TLS; akses Docker
setara administrator host, jadi batasi private key dan siapa yang menjalankan job.
Verifikasi host key lewat kanal terpisah; untuk port SSH non-22, known_hosts harus
memuat entri `[HOST]:PORT`. Script memakai StrictHostKeyChecking, BatchMode dan
IdentitiesOnly; tidak memakai ssh-keyscan otomatis atau host verification off.

Sebelum deployment pertama, operator:

1. Menyelesaikan DNS/port/firewall, membuat network infra `proxy`, provision client
   `btek-roundcube`, claim `mail_access=mail-user`, callback dan email kanonis.
2. Menyiapkan akun pilot pada FILE backend, alias/kuota/DKIM dinamis di runtime;
   `postfix-accounts.cf` nonkosong dan mode 600. Jika perlu bootstrap sebelum
   Compose tersedia, gunakan one-off DMS pinned dengan hanya mount runtime yang
   tepat sesuai [lifecycle](MAILBOX-OPERATIONS.md); jangan mulai dari file akun
   template kosong di atas data existing. Periksa ownership/permission di host.
3. Memasang TLS valid, trusted, cocok hostname/key dan tersisa minimal 24 jam;
   JWKS PEM publik di `keys/btek-roundcube/RS256/KID`, direktori 755/file 644.
   Gunakan hook [renewal](README.md#lets-encrypt-for-smtpimap) yang sudah tersedia.
4. Menyalin `operations.example.json` ke path privat mode 600, mengisi project
   `btek-mail`, compose_files `["/opt/infra/mail/compose.yaml"]`, env_file
   `/opt/infra/mail/.env`, dan state_directory privat untuk lock bersama backup.
   Deployment hanya memakai lock, tidak menginisialisasi atau mengaktifkan backup.
   Isi seluruh field enkripsi/escrow/RTO/alert dan terima backup/restore sebelum
   menerima data produksi, sesuai [runbook backup](BACKUP-OPERATIONS.md).
5. Untuk perubahan pada layanan yang sudah berisi data, membuat backup konsisten
   terenkripsi dan terverifikasi **sebelum** perubahan, mencatat full snapshot ID,
   versi/schema, queue, kuota, alias, fingerprint key dan restore proof. Pastikan
   password recovery dan rollback code/env tersedia. Hentikan provisioning,
   pengeditan akun/JWKS, dan deployment infra yang berpotensi bersamaan.

## Apa yang dilakukan workflow

Runner membuat bundle allowlist: Compose, `.env.example`, operations example,
Markdown runbook, config/scripts/keycloak/monitoring/systemd/tests, serta env
candidate mode 600. `runtime/`, `.env` lokal, cache Python dan material dinamis
tidak disalin. Nilai dotenv ditulis single-quoted agar dolar tidak diekspansi;
newline/NUL/trailing backslash ditolak. Client secret juga dibatasi karakter yang
aman untuk generator PHP image Roundcube (huruf/angka `._~+/=$-`). DES key tetap
24 karakter ASCII. Jangan memakai placeholder. Tidak ada shell tracing, model
Compose/isi env/response credential yang dicetak atau diunggah sebagai artifact CI.

Bundle dikirim lewat SSH terverifikasi ke `.incoming/RELEASE`, bukan disalin ke
runtime. Preflight host memakai candidate env tanpa override variable mail dari
environment shell. Ia memeriksa artefak/bind file, digest image, layout empat
volume tetap, proxy network, host/port, issuer sesuai config JWT Dovecot, akun,
public key, serta trust/hostname/key/expiry TLS. Path runtime/volume live container
tidak boleh berubah. Perubahan DES key ditolak jika container Roundcube existing
masih memakai nilai lain. Pergantian path/volume memerlukan migrasi terpisah.

Lock `operations.lock` yang sama dengan backup/retention/restore, serta
`.install.lock` yang sama dengan hook TLS, menolak operasi bersamaan. Lock ini
tidak menahan pengeditan manual/provisioning yang tidak memakai lock; operator
tetap harus menjaga window. Sesuaikan operations config yang dipakai semua job.

Sesudah preflight, image dipull sebelum perubahan kode. Kode dan `.env` lama
disalin ke `runtime/deploy/RELEASE/` privat; `candidate-images.json` mencatat digest
kandidat. Checkpoint **bukan backup mailbox/SQLite** dan tidak menggantikan Restic.
Pada deployment pertama belum ada kode/env lama untuk rollback. File kode lama
yang tidak lagi ada di release dihapus hanya di direktori kode terkelola setelah
checkpoint; akun/DKIM runtime tidak ditimpa. Env diganti secara atomik.

Kemudian hanya mailserver dan Roundcube direcreate dengan volume yang sama:
`up -d --force-recreate --no-deps --wait --wait-timeout 240`. Recreate diperlukan
agar DMS menjalankan setup dan bind file dengan inode baru terbaca. Tidak ada
`down -v`, penggantian volume, atau penghapusan akun. Native DMS healthcheck,
health kedua container dan SQLite quick_check/tabel inti diperiksa. Job sukses
menyatakan backend sehat; **pilot acceptance masih pending**: uji fresh SSO,
refresh token, inbox, send/receive, kontak/preferences, spam/limiter, alias/kuota,
TLS served, queue serta regresi btek-docs sebelum membuka/mengubah ingress.

Deploy infra berikutnya mempertahankan variable `WEBMAIL_PUBLIC_URL` (default
`https://webmail.bteklabs.com`) saat merender env. Set variable itu di environment
infra `production`, lalu jalankan tahap Caddy sesuai [README](README.md#two-stage-webmail-activation-mail-17)
setelah backend diterima. Mail deploy tidak mengubah route atau service infra.

Pada kegagalan: workflow gagal, private `stage/deploy-error.log` disimpan pada
host jika command mengembalikan error; candidate secret dapat masih ada di staging.
Periksa secara privat, jangan paste log/inspect/env ke CI/chat. Tidak ada automatic
downgrade schema atau restore volume. Perubahan kode dapat sudah sebagian terjadi;
checkpoint dan runtime tetap ada untuk recovery operator. Pada sukses env candidate
staging dihapus; root `.env` dan checkpoint lama tetap dilindungi. Bersihkan staging
dan checkpoint sesuai kebijakan secret/rollback setelah tidak diperlukan.

## Upgrade image dan rollback

1. Catat digest/versi **running** (`docker inspect` secara privat), versi kandidat,
   dan skema database. Baca release notes **setiap versi yang dilewati**, DMS
   upgrade notes serta perubahan Dovecot, Rspamd/Redis, Roundcube/PHP/OAuth/plugins.
   Perhatikan sintaks auth OAuth lokal, issuer/azp/JWKS/claim, filesystem UID/GID,
   volume state, DKIM, Redis AOF, SQLite dan des_key. Jangan hanya mengganti tag latest.
2. Review digest baru dalam `mail/compose.yaml`, uji restore snapshot ke volume baru
   dengan **image lama**, lalu jalankan migrasi kandidat di lab terisolasi. Uji
   acceptance/lifecycle/policy, fresh login dan refresh, kontak/preferences serta
   kompatibilitas rollback. Catat hasil dan batas downgrade. Roundcube image yang
   dipin saat ini memanggil `initdb.sh --update` pada startup dan dapat melanjutkan
   setelah error; jangan mengikuti saran log untuk mengosongkan database produksi.
   Quick_check/tabel ada tidak membuktikan semua migrasi/plugin sudah benar.
3. Setelah backup baru dan maintenance window, buat tag `mail-v...` atau jalankan
   workflow pada ref yang direview. Recreate memutus sesi mail; ukur downtime,
   kapasitas host 2-core/4-GB, egress dan backlog sebelum menutup change.

Jika rollback **schema/state kompatibel**, pertahankan current runtime, siapkan
checkpoint lama sebagai stage baru dan jalankan helper saat window terkontrol.
Tinjau env checkpoint: client secret, issuer dan key harus cocok kondisi Keycloak
saat ini; jangan memulihkan credential yang sudah dicabut. Contoh pada host,
dengan path/release yang benar-benar telah direview:

```sh
cd /opt/infra/mail
umask 077
install -d -m 700 .incoming/rollback-RELEASE
cp -a runtime/deploy/PREVIOUS-RELEASE/. .incoming/rollback-RELEASE/
python3 -B scripts/deploy-mail.py preflight --root /opt/infra/mail \
  --stage /opt/infra/mail/.incoming/rollback-RELEASE --release rollback-RELEASE \
  --operations-config /etc/btek-mail/operations.json
python3 -B scripts/deploy-mail.py apply --root /opt/infra/mail \
  --stage /opt/infra/mail/.incoming/rollback-RELEASE --release rollback-RELEASE \
  --operations-config /etc/btek-mail/operations.json
```

Pilih direktori staging baru; jangan menimpa rollback sebelumnya. Helper akan
menyimpan checkpoint kondisi gagal sebelum memasang kode/env lama. Ulangi seluruh
pilot checks, bukan hanya status running. Jika schema/state tidak kompatibel atau
tidak diketahui, **jangan** menjalankan image lama pada volume yang telah dimigrasi.
Tahan trafik, restore pre-upgrade snapshot ke project/volume baru mengikuti runbook
backup, pulihkan Keycloak jika diperlukan, rekonsiliasi pesan sejak snapshot dan
baru lakukan cutover terkontrol. Kehilangan history limiter mengharuskan hold
submission satu window penuh sesuai README; jangan mengosongkan Redis untuk bypass.

## Rotasi secret dan key

**Client secret `btek-roundcube`:** simpan backup/escrow dan tentukan window.
Provisioning helper sengaja tidak meregenerasi secret existing. Admin dengan hak
hanya client mail melakukan Regenerate Secret pada client tersebut; jangan memakai
admin realm untuk mengubah client btek-docs. Jika overlap secret diperlukan, review
dan uji policy rotasi **yang dibatasi ke client ini** pada versi Keycloak terpasang.
Jangan mengasumsikan secret lama tetap berlaku; tanpa overlap yang terbukti,
jadwalkan gangguan login/refresh sampai secret baru terpasang. Perbarui secret
GitHub `ROUNDCUBE_OAUTH_CLIENT_SECRET`, deploy kembali, uji fresh login dan
refresh token setelah expiry, lalu invalidasi secret sekunder/lama sesuai policy
dan periksa penolakan credential lama. Catat waktu/UUID client tanpa nilai secret.
Rollback secret di Roundcube hanya mungkin jika Keycloak masih menerima secret
tersebut; jika tidak, roll forward. Tidak mengubah global realm/client policy
tanpa keputusan operator dan uji regresi btek-docs.

**DES/session encryption key:** deploy biasa mempertahankannya dan menolak perubahan
diam-diam. Jika kompromi/rotasi diperlukan, pilih maintenance terpisah: backup data
dan secret lama, tahan akses webmail, hentikan Roundcube, tinjau penyimpanan token
dan plugin pada versi terpasang, invalidasi sesi/token mail serta hapus/reset hanya
cache autentikasi yang disetujui dengan prosedur teruji pada clone SQLite.
Jangan hapus database/users/contacts/preferences untuk memaksa login ulang.
Ganti key 24 karakter pada env host **dan** GitHub, recreate Roundcube manual,
validasi login/refresh dan data personal, lalu lanjutkan workflow setelah running
container memakai key yang sama. Backup lama membutuhkan key lama, jadi simpan
escrow sesuai retensi. Rotasi ini tidak dilakukan otomatis oleh workflow.

**TLS:** gunakan Certbot DNS-01 + hook instalasi yang memvalidasi pasangan dan
restart DMS; dry-run renewal, lalu verifikasi chain/hostname/fingerprint yang
benar-benar disajikan SMTP STARTTLS dan IMAPS. Jangan mencampur key/cert release.
Deploy dan backup berbagi lock dengan hook. DNS credential hanya di host privat,
bukan secret deploy aplikasi. Catat failure dan perbaiki sebelum expiry.

**JWKS/signing key:** tetap operasi Keycloak terpisah. Pasang public key baru
pada `btek-roundcube/RS256/KID` sebelum token baru dipakai, jaga readability,
uji token lama/baru dan audience/role/expiry; pertahankan key lama sampai seluruh
token sah yang ditandatanganinya kedaluwarsa sesuai policy. Jika key kompromi,
ikuti revocation/kick/hold pada lifecycle runbook; local JWT validation tidak
memberikan logout seketika. Jangan menghapus semua key saat rotasi.

**SSH/backup keys:** ganti identitas klien khusus dan verified known_hosts setelah
fingerprint dikonfirmasi; uji koneksi sebelum mencabut key lama. Untuk enkripsi
Restic gunakan prosedur key management Restic yang direview dan salinan recovery
luar host, bukan mengganti file password saja lalu kehilangan akses repository.
Tidak ada credential asli yang dimasukkan dalam checklist/log perubahan.

## Pemeriksaan harian

- Tinjau health DMS/Roundcube, queue count/oldest age, delivery/bounce/SMTP reject,
  antispam dan auth/SSO failure; validasi laporan pengguna dan jangan menganggap
  issuer discovery saja cukup sebagai bukti login/refresh.
- Tinjau disk/inode/tren pertumbuhan, log rotation, peak CPU/RAM/IO, expiry dan
  renewal TLS, age/status backup serta retensi, alert stale/missing dan acknowledgement.
  Ambang dan receiver mengikuti [monitoring](BACKUP-OPERATIONS.md#monitoring-dan-alert).
- Periksa postmaster/abuse, kapasitas/kuota mailbox, daily incident/change record,
  backup setiap 14 hari dan expiry per snapshot; jadwalkan restore drill dan review
  security release. Jangan hapus snapshot/state untuk menghilangkan alarm.

Referensi resmi:
[Compose up/volume preservation](https://docs.docker.com/reference/cli/docker/compose/up/),
[GitHub deployment controls](https://docs.github.com/en/actions/how-tos/deploy/configure-and-manage-deployments/control-deployments),
[DMS releases/upgrade notes](https://github.com/docker-mailserver/docker-mailserver/releases),
[Dovecot upgrade](https://doc.dovecot.org/latest/installation/upgrade/2.3-to-2.4.html),
[Roundcube releases](https://github.com/roundcube/roundcubemail/releases),
[Roundcube upgrade instructions](https://github.com/roundcube/roundcubemail/blob/master/UPGRADING),
[Keycloak client secret rotation](https://www.keycloak.org/docs/latest/server_admin/index.html#_client-secret-rotation).
Gunakan dokumentasi versi target; tautan latest bukan bukti kompatibilitas versi produksi.
