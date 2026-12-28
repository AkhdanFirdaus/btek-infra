# Monitoring, backup, dan pemulihan mail (MAIL-26–28)

Kredensial [SMTP aplikasi](APP-SMTP.md) berada pada bind runtime
`MAIL_CONFIG_DIR/app-smtp` dan ikut snapshot konsisten terenkripsi, termasuk
database sasldb, maps, registry dan generasi. Seluruhnya secret yang dapat
dipulihkan. Output credential per aplikasi di luar bind harus disimpan dalam
secret manager/escrow terpisah. Restore menyiapkan network aplikasi internal baru;
uji autentikasi sebelum menghubungkan consumer, dan review credential yang dapat
aktif kembali setelah restore snapshot lama.

Semua perintah produksi dijalankan operator pada host mail. Template tidak
mengaktifkan timer, menghubungi server backup, atau mengubah mailbox produksi.
Gunakan `python3 -B mail/tests/backup-restore.py` untuk rehearsal sintetis lokal;
bukti dan material privat berada di `mail/runtime/backup-restore/` yang diabaikan Git.

## Keputusan dan persiapan sebelum aktivasi

Tujuan yang diberikan pengguna adalah `sftp:libra@202.83.121.172:/home/libra/backups`.
`/home/libra/.ssh/` berada **di server backup**. Direktori itu bukan sumber private
key klien yang akan dipasang pada helper di server mail. Jangan menyalin private
key server backup ke server mail. Siapkan identitas klien khusus pada server mail,
pasang public key pada akun backup, dan verifikasi fingerprint host melalui jalur
terpisah sebelum menulis `known_hosts`. Batasi akses akun/direktori repository dan
uji kapasitas, SSH noninteraktif, read/write/lock/delete/prune sebagai operator.
Tidak ada koneksi ke tujuan tersebut dalam rehearsal lokal.

Salin `operations.example.json` ke `/etc/btek-mail/operations.json` (mode 600).
Sesuaikan path checkout/Compose/env, state privat mode 700, direktori restore,
lokasi password Restic mode 600, direktori SSH lokal mode 700, pemegang kunci,
**lokasi salinan pemulihan password di luar host**, RTO dalam detik, mailbox
operasional kanonis, serta pemilik dan rute penerima alert. Jangan taruh password,
private key, token, atau Compose hasil render di Git/chat. Field wajib kosong
menolak operasi repository sebelum layanan dihentikan. Password Restic hilang
berarti backup tidak dapat didekripsi; simpan salinan pemulihan yang dapat diakses
operator pengganti, terpisah dari repository dan host mail. Lindungi juga SSH key.

Pull helper Restic yang dipin digest (konstanta `RESTIC` di script) sebelum window
maintenance. Script memerlukan Python 3.10+, Docker lokal dan Compose v2; helper
tidak menerima socket Docker. SFTP memakai OpenSSH dengan known_hosts dan identity
default dari direktori klien yang dipasang read-only sebagai `/root/.ssh`.
Untuk key bernama khusus, gunakan `config` SSH dengan IdentityFile `/root/.ssh/...`,
BatchMode yes, StrictHostKeyChecking yes. Uji akses dengan helper yang sama.
Hostname pada config tetap harus tervalidasi; jangan nonaktifkan host verification.

## Postmaster, abuse, sender dan bounce

Set `operations_mailbox` ke mailbox kanonis lokal yang benar-benar ada, berkuota,
dan dipantau operator; selaraskan `MAIL_POSTMASTER_ADDRESS=postmaster@DOMAIN`.
Tinjau rencana terlebih dahulu:

```sh
python3 mail/scripts/mail-operations.py --config /etc/btek-mail/operations.json service-addresses
python3 mail/scripts/mail-operations.py --config /etc/btek-mail/operations.json --apply service-addresses
```

Script menolak konflik akun/alias, membuat alias penerimaan postmaster dan abuse,
serta deny envelope send-as untuk alias; kemudian recreate DMS agar chain native
submission aktif. Ini menyebabkan jeda singkat. Verifikasi health, dua alias,
delivery lokal, dan akses operator setelahnya. Jika diperlukan mailbox terpisah
atau hak send-as, putuskan secara eksplisit dan kelola manual; jangan jalankan
helper receive-only untuk kebijakan tersebut. Alias penerimaan bukan identitas SSO.

Submission tetap memerlukan OAuth, proteksi sender/role dan limit akun yang sudah
ada. Jangan membuat sender catch-all atau open relay. Postfix harus menerima
null envelope sender `<>` untuk DSN yang sah pada penerima lokal, menolak penerima
tidak dikenal saat RCPT (sebelum menerima DATA), dan tidak memantulkan spam ke
alamat pengirim palsu. Uji eksternal DSN, forwarding, serta delivery provider lain
tetap gate pilot produksi. Rehearsal lokal mengirim DSN sintetis hanya ke alias lokal.

## Snapshot konsisten dan jadwal

```sh
python3 mail/scripts/mail-operations.py --config /etc/btek-mail/operations.json init
python3 mail/scripts/mail-operations.py --config /etc/btek-mail/operations.json backup
python3 mail/scripts/mail-operations.py --config /etc/btek-mail/operations.json --if-due backup
python3 mail/scripts/mail-operations.py --config /etc/btek-mail/operations.json check
```

`init` hanya sekali untuk repository baru. `backup` memvalidasi kredensial/repository
sebelum downtime, mengambil lock lokal, menghentikan Roundcube lalu DMS, memastikan
keduanya berhenti, dan membaca mount aktual lewat helper Restic read-only. Lock
instalasi sertifikat juga dipegang selama snapshot/resume; renewal yang sedang
berjalan menolak backup sebelum stop. Jadwalkan perubahan akun/alias/JWKS/config
di luar window backup: administrasi dari luar container masih dapat menulis bind
data meskipun DMS berhenti. Jangan provisioning/deploy bersamaan dengan job. Arsip
terenkripsi mencakup empat volume mail-data/state/log/SQLite, seluruh bind config
yang terlihat container (termasuk nested override), akun/hash, alias, kuota/Sieve,
DKIM, TLS, JWKS, Redis AOF/counter, secret enkripsi sesi/client Roundcube, konfigurasi
Compose mail yang sudah di-resolve, dan salinan config/script pemulihan. Tidak ada
dump `.env` mentah yang dapat memasukkan secret bootstrap infra yang tidak terkait.
Mailbox, state SQLite, serta secret pemulihan tidak boleh disalin ketika masih ditulis.

Blok `finally` menjalankan `compose up -d --no-deps` hanya untuk layanan yang tadinya
berjalan, termasuk pada kegagalan/timeout transfer. Layanan yang tadinya berhenti
tetap berhenti. Snapshot baru diberi tag complete setelah backup exit 0 dan resume
berhasil; snapshot incomplete/pending tidak tersedia untuk restore. Status terakhir
menyimpan ID/time backup sukses, tidak diganti sukses palsu ketika backup gagal.
File error hanya ada pada state privat. Periksa health dan login setelah backup;
`up -d` sendiri bukan bukti aplikasi sudah sehat. RTO/downtime produksi perlu diukur.

Timeout transfer tidak membatasi seluruh downtime: stop/up/health menambah durasi.
Proses yang dibunuh SIGKILL, host mati atau Docker mati tidak dapat menjalankan
`finally`. Operator harus memeriksa status dan menjalankan `up -d --no-deps
mailserver roundcube`, lalu health/probe; pastikan tidak ada helper/lock repository
yang masih bekerja sebelum recovery/unlock. Jangan `unlock` repository yang aktif.
Keycloak/DB infra tetap dibackup melalui prosedur infra terpisah; arsip mail bukan
pengganti backup realm, user/role, signing key, client dan database Keycloak.

Template `systemd/btek-mail-backup.{service,timer}` memeriksa deadline setiap jam
(Persistent catch-up). Backup due setelah 14 hari dari snapshot sukses, sehingga
jadwal normal dapat terlambat hingga satu jam ditambah kegagalan yang harus ditangani.
Perubahan hingga sekitar 14 hari dapat hilang jika host hilang. Perhatikan bandwidth
dan window downtime; jika transfer penuh melewati batas, atur window yang diterima
dan kapasitas berdasarkan pengukuran operator. Restic melakukan backup incremental.

## Retensi dua tahun per snapshot

```sh
python3 mail/scripts/mail-operations.py --config /etc/btek-mail/operations.json retention
python3 mail/scripts/mail-operations.py --config /etc/btek-mail/operations.json --apply retention
```

Preview menampilkan ID expired; apply hanya melupakan ID milik project ini dengan
tag mail lengkap/pending, lalu prune dan check. Kedaluwarsa adalah waktu pembuatan
masing-masing snapshot ditambah dua tahun kalender UTC (29 Februari menjadi
28 Februari). Backup baru tidak memperpanjang snapshot lama. Timestamp masa depan
menolak penghapusan. Snapshot/tag project lain tidak disentuh. Jangan memakai
`--keep-within 2y`: Restic menghitungnya relatif terhadap snapshot terbaru.
Timer retention terpisah setiap hari, sehingga backup gagal tidak menahan expiry.
Kegagalan timer/prune wajib menjadi insiden operator; repository bukan jaminan
immutability terhadap akun backup yang kompromi. Evaluasi salinan offline/immutable
dan uji kebijakan provider sebelum mengklaim perlindungan ransomware.

## Restore yang aman dan bukti RTO

```sh
python3 mail/scripts/mail-operations.py --config /etc/btek-mail/operations.json restore FULL_64_HEX_SNAPSHOT_ID btek-mail-restore-INCIDENT
```

Gunakan nama lowercase unik. Script hanya menerima snapshot complete project
terpilih, memverifikasi manifest, membuat empat volume **baru**, memulihkan dengan
`restic restore --verify`, dan menulis `compose.restore.json` privat. Target/volume
yang sudah ada ditolak. Tidak ada start otomatis: template tidak mempublikasikan
port dan kedua network bersifat internal. Queue yang dipulihkan dapat memuat pesan
tertunda: pertahankan egress/SMTP tertutup sampai rekonsiliasi agar tidak mengirim ulang.

Pada host recovery yang telah disiapkan (Docker/image yang sama dan kunci password
tersedia), pilih snapshot di dalam retensi, mulai stopwatch insiden dan gunakan
prosedur di atas. Untuk rehearsal, siapkan ingress/CA/client callback lab terpisah
serta Keycloak yang dipulihkan atau realm uji sesuai backup infra. Sambungkan jaringan
SSO secara sengaja dan tetap tahan egress SMTP. Jangan sambungkan alias proxy dari
project baru ke ingress produksi tanpa tinjauan. Setelah start, periksa ownership
UID/GID, health, akun/kuota/alias/Sieve, isi mailbox dan jumlah/pesan contoh, kontak
dan preferences SQLite, key DKIM/TLS/JWKS, Redis, validasi sertifikat serta login
SSO baru dan token tidak sah. Cocokkan secret client/session dengan Keycloak.

Catat waktu dari dimulainya pemulihan hingga seluruh pemeriksaan fungsional lulus,
bandingkan dengan RTO yang disetujui dan catat ukuran data/kecepatan jaringan.
`file_restore_seconds` hanya waktu restore file, **bukan** RTO layanan;
`rto_validation_pending` tetap true sampai operator menerima bukti fungsional.
Rekonsiliasi perubahan setelah snapshot sebelum cutover. Jangan menimpa volume
lama; pertahankan untuk investigasi dan rollback. Bersihkan hanya resource rehearsal
yang nama/label dan path-nya sudah diverifikasi. Hapus repository uji hanya jika
bukti tidak lagi dibutuhkan, bukan sebagai langkah cleanup produksi.

## Monitoring dan alert

```sh
python3 mail/scripts/mail-monitor.py --config /etc/btek-mail/operations.json
```

Probe read-only mengukur health DMS/Roundcube, jumlah/umur queue, SMTP reject dan
auth failure pada maksimum 5000 baris log lima menit, counter scan/reject/defer
Rspamd, disk, chain/hostname/expiry IMAPS, discovery issuer HTTPS, umur backup dan
kegagalan job. Discovery bukan bukti login end-to-end; jalankan smoke login pilot
dan review auth log setelah perubahan Keycloak/JWKS. Rspamd counter reset saat
restart; log-line count bukan jumlah unik pengguna/pesan atau counter monotonik.
Gunakan baseline trafik untuk menginterpretasikan reject/spam, jangan membuka
controller Rspamd atau Redis ke host/publik untuk scraping.

Default disk warning/critical 80%/90%, cert 14/3 hari, backup due/stale 14/15 hari;
queue dan auth thresholds ada dalam JSON. Tidak ada isi pesan, alamat pengguna,
token atau log mentah dalam metrik publik. Status/error detail berada pada state
privat. Maintenance hanya menurunkan alert service menjadi warning selama window
terbatas, tidak menyembunyikan stale backup maupun kegagalan SSO/disk.

Template monitor lima menit menulis metrik atomik ke textfile collector node_exporter;
siapkan direktori sesuai host, terapkan `monitoring/prometheus-rules.yml` pada
Prometheus yang meng-scrape collector, dan konfigurasikan receiver Alertmanager
nyata. Alarm stale/absent mendeteksi collector/script mati. Alarm warning/critical
merangkum probe; detail lokal ada di `monitor-status.json`. Uji rute alert dan
acknowledgement ke penanggung jawab sebelum mengaktifkan backup/retention timer.
Timer retention/backup juga harus dipantau oleh mekanisme systemd failed-unit host
(retention dapat gagal walau umur backup masih segar). Tidak ada pesan yang dikirim
script ini. Alert recipient/owner belum diberikan, sehingga pengiriman alert belum
divalidasi. MTA-STS/TLS-RPT tetap ditunda sampai DNS, sertifikat dan SMTP publik
stabil; jangan menerbitkan kebijakan enforce pada tahap ini.

Referensi: [Restic retention](https://restic.readthedocs.io/en/stable/060_forget.html),
[restore](https://restic.readthedocs.io/en/stable/050_restore.html),
[SFTP](https://restic.readthedocs.io/en/stable/030_preparing_a_new_repo.html#sftp).
