# Implementation plan: Docker Mailserver, Roundcube, dan Keycloak

Tanggal: 2 November 2026. Status: PoC SSO lokal berhasil dan Compose mail sudah ditulis; integrasi produksi, operasi, dan cutover belum selesai.

## Tujuan

Ekstensi untuk aplikasi Docker satu host: [rencana SMTP aplikasi](app-smtp-plan.md)
dan [runbook SMTP aplikasi](../mail/APP-SMTP.md). Endpoint internal 2525 memakai
credential Cyrus SASL per aplikasi dan tetap melewati kebijakan pengiriman DMS;
password aplikasi tidak membuka IMAP atau menggantikan OAuth webmail.

Menyediakan mailbox organisasi menggunakan Docker Mailserver (DMS), webmail Roundcube, dan autentikasi melalui Keycloak eksisting. Konfigurasi deployment dan runbook dimiliki `btek-infra`. Akun dan sesi organisasi memakai realm eksisting; data email disimpan persisten dan dapat dipulihkan.

Rencana ini melanjutkan batas kepemilikan dalam [rencana pemisahan service](20261023-separate-services-plan.md). Rencana tersebut tetap menjadi sumber status pemisahan infra/app; checklist berikut khusus penambahan mail. Tahap implementasi mengikuti AGENTS.md serta skills ponytail, karpathy-guidelines, dan sixwhyo yang diwajibkan proyek.

## Kondisi repository yang sudah diperiksa

- `compose.yaml` infra berisi Caddy, Keycloak 26.8.1, PostgreSQL khusus Keycloak, dan RustFS. Network eksternal bersama bernama `proxy`; database Keycloak memakai network privat.
- Caddy melayani `sso.bteklabs.com`, `s3.bteklabs.com`, `storage.bteklabs.com`, dan `desk.bteklabs.com`.
- Workflow `.github/workflows/deploy-infra.yml` menyalin daftar file eksplisit ke `/opt/infra`, lalu menjalankan Compose project `btek-infra`. File mail baru perlu jalur deployment tersendiri.
- Backup infra saat ini meliputi database Keycloak dan volume RustFS. Mail dan state SQLite Roundcube belum tercakup.
- Realm `btek`, client `btek-docs-app`, dan role `btek-docs-user` diprovision dari repo `btek-docs`. Script yang diperiksa mempertahankan client lain, tetapi juga memperbarui beberapa pengaturan realm global. Integrasi mail perlu pemeriksaan regresi terhadap provisioning tersebut.
- Temuan repository berasal dari source lokal. Snapshot host dan DNS awal tercatat di MAIL-01–04; peak penggunaan, PTR aktual, dan kesehatan stack mail produksi belum diverifikasi.

## Keputusan arsitektur

1. `mail/compose.yaml` dengan project `btek-mail` sudah ditambahkan di repo `btek-infra`. Runtime awal direncanakan satu host dengan infra, direktori `/opt/infra/mail`; penempatan final bergantung preflight port, IP, dan kapasitas. Project terpisah memberi siklus deploy mail sendiri. Gunakan jalur deployment tersendiri agar deployment infra tidak menghentikan mail.
2. Service baru: `mailserver` dan `roundcube`. Untuk satu replica dan 1–10 mailbox, gunakan SQLite bawaan Roundcube pada volume persisten untuk menghindari container database tambahan; mailbox tetap di storage DMS. Tinjau PostgreSQL jika jumlah pengguna, pola akses, atau kebutuhan multi-replica berubah. Jangan memakai database Keycloak.
3. Usulan alamat: domain mailbox `bteklabs.com`, FQDN SMTP/IMAP `mail.bteklabs.com`, webmail `webmail.bteklabs.com`. Ini default perencanaan, belum keputusan DNS atau perintah mengganti MX. Inventaris MX dan provider eksisting terlebih dahulu.
4. Roundcube bergabung ke `proxy` menggunakan alias unik `btek-mail-roundcube`; Caddy meneruskan HTTPS webmail ke HTTP internal Roundcube. DMS dan Roundcube berbagi network mail tersendiri. Network mail perlu egress ke DNS, server mail tujuan, dan issuer HTTPS; jangan mengisolasinya dengan cara yang memutus egress.
5. DMS mempublikasikan TCP 25 untuk pertukaran antarmailserver. Untuk tahap awal, IMAP dan submission hanya tersedia bagi Roundcube di network mail. Port 993/465/587 publik dibuka hanya bila klien desktop/mobile disertakan dalam scope lanjutan. Port 80/443 tetap ditangani Caddy. Perbarui README infra yang saat ini menyatakan hanya Caddy mempublikasikan port host.
6. Gunakan image upstream dengan versi/digest tetap setelah pembuktian kompatibilitas DMS, Dovecot, Roundcube, dan Keycloak. Jangan memakai tag bergerak sebagai kontrak produksi atau menaikkan versi Keycloak hanya demi mail.
7. Autentikasi memakai OAuth2/OIDC bawaan Roundcube dan XOAUTH2/OAUTHBEARER pada DMS. Roundcube menggunakan access token untuk IMAP dan SMTP; jangan memperlakukan ID token sebagai bearer token mail. Login proxy saja belum memenuhi alur autentikasi mailbox.
8. Pakai realm `btek` di `https://sso.bteklabs.com/realms/btek`, client confidential baru `btek-roundcube`, dan role client `mail-user`. Infra memiliki client, role, dan mapper mail; btek-docs tetap memiliki client/role aplikasi. Jangan import ulang realm, mereset user, atau mengubah flow global saat menambah client.
9. Mailbox diprovision melalui `ACCOUNT_PROVISIONER=FILE` dan CLI resmi DMS pada tahap awal. Keycloak mengautentikasi pengguna; akun SSO baru tidak otomatis membuat mailbox. Aktivasi memerlukan mailbox serta hak mail yang sesuai. Manajemen mailbox dilakukan operator melalui runbook.
10. SSO menjadi jalur login webmail. Credential mailbox lokal, bila dibutuhkan oleh provisioner, dibuat acak dan disimpan terbatas; autentikasi password IMAP/SMTP harus ditolak atau dibatasi secara eksplisit pada konfigurasi yang sudah diverifikasi. Jangan mengganti SSO dengan penyamaan password Keycloak dan DMS.

## Alur target

```mermaid
sequenceDiagram
    participant U as Browser
    participant R as Roundcube via Caddy
    participant K as Keycloak realm btek
    participant M as DMS: Dovecot/Postfix
    U->>R: Buka webmail
    R->>K: Authorization Code Flow
    K-->>R: Callback, kemudian pertukaran code
    R->>M: IMAP/SMTP dengan access token
    M->>K: Validasi token dan identitas mail
    K-->>M: Identitas/status sesuai konfigurasi
    M-->>R: Akses mailbox yang sudah diprovision
    R-->>U: Inbox / hasil pengiriman
```

Issuer harus konsisten dengan URL HTTPS publik dan dapat diakses browser, Roundcube, dan DMS. Gunakan DNS/routing internal yang benar apabila loopback ke IP publik tidak tersedia; pertahankan pemeriksaan sertifikat.

## Daftar perubahan yang direncanakan

| Lokasi | Isi |
| --- | --- |
| `todo/20261102-mailserver-roundcube-keycloak-plan.md` | Checklist dan bukti pelaksanaan. |
| `mail/compose.yaml`, `mail/.env.example` | Dua service mail, network, volume, healthcheck, limits, dan referensi secret. |
| `mail/config/roundcube/*.php` | Provider OAuth, host IMAP/SMTP tetap, TLS, dan konfigurasi sesi. |
| `mail/config/dms/` | Template nonrahasia OAuth, TLS, Rspamd, dan kebijakan DMS. |
| `mail/keycloak/` dan `mail/scripts/provision-keycloak-client.*` | Definisi client/role/mapper dan provisioning idempotent dengan akses terbatas. |
| `mail/scripts/` | Administrasi mailbox, backup/restore, pemasangan sertifikat, dan smoke check. |
| `.github/workflows/deploy-mail.yml` | Preflight, penyalinan artefak mail, deploy project mail, dan pengecekan hasil. |
| `Caddyfile`, `compose.yaml`, workflow infra | Route/variable webmail, penyaluran variable ke Caddy, dan prosedur reload route. |
| `.gitignore`, `README.md`, `mail/README.md` | Rahasia/data yang dikecualikan dan runbook operasi. |

Database, email, state DMS, akun beserta hash password, private key DKIM/TLS, token, client secret, dan backup tidak masuk Git. Template hanya berisi placeholder. Hindari menampilkan hasil Compose yang sudah memuat secret di log CI.

## Tahap 0 — Selesaikan perencanaan

- [x] Minta kebutuhan dan tetapkan tiga komponen utama sesuai instruksi pengguna.
- [x] Baca AGENTS.md, rencana pemisahan service, Compose, Caddy, workflow deploy, serta backup infra.
- [x] Periksa kepemilikan provisioning realm/client pada btek-docs.
- [x] Rujuk dokumentasi resmi OAuth Roundcube, OAuth DMS, serta endpoint OIDC Keycloak.
- [x] Susun arsitektur, dependensi, checklist, kriteria penerimaan, dan rollback dalam dokumen ini.
- [x] Pisahkan pekerjaan kode, tindakan manual Ubuntu, tindakan DNS/Keycloak/backup di luar host, serta keputusan operator pada antrean kerja berikut.

## Antrean kerja setelah Compose mail

Checklist MAIL-01–37 di bawah tetap menjadi sumber bukti dan status. Checklist berikut memisahkan artefak yang dapat ditulis di repository dari tindakan operator. Satu nomor MAIL dapat muncul di kedua sisi: script yang selesai ditulis belum berarti script sudah dijalankan atau hasilnya diverifikasi pada host produksi.

### A. Pekerjaan kode di repository / PoC lokal

- [x] **MAIL-13–16:** Tambahkan project Compose `mail/`, konfigurasi DMS/Roundcube, volume, network, OAuth, TLS, dan batas resource awal. Hasil saat ini baru konfigurasi; belum ada layanan mail produksi yang berjalan.
- [x] **MAIL-12, MAIL-31:** Lengkapi PoC lokal untuk refresh token, logout, pencabutan role, Keycloak tidak tersedia, serta validasi konfigurasi dan network terisolasi. Suite reproducible `mail/tests/acceptance.py` lulus 6 Desember 2026; hasil dan batas uji dicatat pada bagian pelaksanaan MAIL-12/31 di bawah. Uji hostname produksi tetap di MAIL-34 dan preflight host pada antrean B tetap terbuka.
- [x] **MAIL-17–19:** Siapkan perubahan Caddy, helper pemasangan/renewal sertifikat, dan konfigurasi DMS untuk rate/ukuran pesan, log, serta healthcheck. Route/variable yang sudah ada divalidasi; helper kini memverifikasi chain/hostname dan memakai lock. Limiter strict 100 submission per rolling 60 menit, Redis persisten/fail-closed, healthcheck dan policy runtime diuji lokal 7 Desember 2026. Tidak ada aktivasi route/ACME/deployment produksi; gate manual B/C tetap terbuka.
- [x] **MAIL-20, MAIL-24:** Tulis provisioning client/dedicated scope/role mail yang idempotent dan pemeriksaan regresi btek-docs. `mail/scripts/provision-keycloak-client.py` serta suite `mail/tests/keycloak-provisioning.py` lulus 6 Desember 2026. Script hanya mengelola resource client mail; bootstrap binding scope bersama/FGAP, credential produksi, serta eksekusi dan regresi produksi tetap pekerjaan operator di B/C.
- [x] **MAIL-21–23:** Tulis runbook dan perintah administrasi mailbox, alias, perubahan email, serta onboarding/offboarding. `mail/MAILBOX-OPERATIONS.md` dan rehearsal `mail/tests/mailbox-lifecycle.py` selesai; 8 pemeriksaan lokal lulus 7 Desember 2026. Pengguna menetapkan bahwa retensi/arsip/hapus/forward belum diputuskan dan wajib keputusan operator; tidak ada otomatisasi disposition. Penggunaan akun nyata/migrasi tetap menunggu kebijakan dan gate produksi B/C.
- [x] **MAIL-26–28:** Tulis template monitoring dan script backup/restore dengan parameter tujuan luar host, kredensial privat, pemegang/lokasi pemulihan kunci, RTO serta owner/receiver alert. Jadwal 14 hari dan retensi dua tahun kalender per snapshot mengikuti keputusan pengguna. Rehearsal lokal terisolasi lulus; backup/restore dan penerimaan produksi tetap antrean B/C.
- [x] **MAIL-29–30:** Tulis workflow deploy mail terpisah, preflight, checkpoint/rollback, upgrade, dan prosedur rotasi secret. Helper serta transport CI diuji lokal; input privat tidak masuk Git/log CI. Eksekusi workflow dan penerimaan produksi tetap antrean B/C.
- [x] **MAIL-03, MAIL-05:** Siapkan lembar peak/kapasitas `mail/HOST-READINESS.md` dan audit realm read-only `mail/keycloak/READINESS.md`. Discovery publik diulang 7 Desember 2026 dan lulus; angka peak/pertumbuhan/backup serta konfigurasi actual email/MFA/izin admin tetap diisi operator. Tidak mengubah limit atau realm global dan tidak menganggap WSL sebagai host produksi.

### B. Pekerjaan manual pada server Ubuntu tujuan

- [x] **MAIL-03:** Ukur peak CPU, RAM/swap, I/O, disk, dan container saat beban representatif; tetapkan kuota, limit, serta ambang alert dari hasilnya. **Selesai menurut konfirmasi operator pada 7 Desember 2026 untuk pilihan baris ini.** Angka peak dan evidence rinci belum dilampirkan; tidak diklaim sebagai pengukuran independen agen.
- [x] **MAIL-04, MAIL-31:** Periksa IP `202.83.121.173`, listener port 25, firewall, egress SMTP/DNS/HTTPS, serta resolusi issuer Keycloak dari host dan container. Periksa network Docker `proxy` sebelum menjalankan stack. **Selesai menurut konfirmasi operator, 7 Desember 2026**; hasil command rinci belum dilampirkan.
- [x] **MAIL-18:** Pasang sertifikat dan private key `mail.bteklabs.com` pada path runtime dengan izin terbatas; jalankan renewal dan verifikasi DMS menyajikan sertifikat baru. Metode ACME/credential DNS ditetapkan terlebih dahulu. **Selesai menurut konfirmasi operator, 7 Desember 2026**; bukti issuance/renewal/served certificate belum dilampirkan.
- [x] **MAIL-08–11, MAIL-20–21:** Setelah client/role Keycloak tersedia, isi `.env` dan material public key JWKS pada direktori runtime, provision mailbox pilot lewat CLI DMS, lalu cocokkan email mailbox dengan identitas SSO. Secret tidak dimasukkan ke repository. **Selesai menurut konfirmasi operator, 7 Desember 2026**; tidak membaca secret produksi untuk mencatat status ini.
- [x] **MAIL-17, MAIL-29, MAIL-31:** Salin artefak deploy, jalankan preflight Compose, hidupkan backend mail, periksa log/health, kemudian terapkan dan reload route Caddy sesuai pilihan akses webmail. Catat perintah dan hasil sebenarnya. **Operator mengonfirmasi 7 Desember 2026: email telah dideploy pada server target dan dapat digunakan melalui https://webmail.bteklabs.com.** Tidak ada deploy ulang atau pemeriksaan server independen oleh agen pada pembaruan ini.
- [ ] **MAIL-19, MAIL-26:** Periksa Rspamd, queue, anti-spoofing, log rotation, resource limit, disk, sertifikat, dan alert di host. Sesuaikan konfigurasi kode jika hasil runtime menuntut perubahan.
- [ ] **MAIL-27–28:** Jalankan backup terenkripsi ke tujuan di luar host dan latihan restore ke project/volume terisolasi; periksa mailbox, alias, SQLite, DKIM, TLS, serta secret pemulihan. Catat waktu pemulihan aktual.
- [ ] **MAIL-24, MAIL-32–35:** Jalankan uji regresi btek-docs, kirim/terima eksternal, penolakan open relay, matriks SSO produksi, dan restart/recreate tanpa kehilangan data.
- [ ] **MAIL-36–37:** Setelah pilot dan restore lulus, lakukan cutover terjadwal bila MX perlu diubah; pantau queue, bounce, SSO, delivery, kapasitas, dan error. Catat bukti serta rollback yang tersedia.

### C. Pekerjaan manual di luar server Ubuntu

- [ ] **MAIL-04, MAIL-25, MAIL-36:** Operator DNS/provider mengatur PTR, mengaudit MX/SPF/DMARC, mempublikasikan DKIM, dan mengatur TTL/cutover. Kemampuan mengatur PTR sudah dikonfirmasi, tetapi record aktual belum ada.
- [ ] **MAIL-05, MAIL-08–11, MAIL-20, MAIL-24:** Admin Keycloak memeriksa realm aktual, membuat client/scope/role mail, menegakkan email terverifikasi, lalu memeriksa regresi client btek-docs. Jalankan script yang disiapkan di bagian A dengan hak terbatas.
- [ ] **MAIL-06, MAIL-28:** Operator menentukan tujuan backup di luar host, retensi, RPO/RTO, dan penanggung jawab pemulihan.

### Menunggu keputusan operator

| Keputusan | Default sementara | Item yang tertahan |
| --- | --- | --- |
| Konfirmasi domain mailbox dan hostname final | `bteklabs.com`, `mail.bteklabs.com`, `webmail.bteklabs.com` sesuai DNS saat ini. | Aktivasi MAIL-17–18, MAIL-25, MAIL-36. |
| Akses webmail publik atau VPN/IP | Dikonfirmasi 11 November 2026: webmail publik melalui HTTPS dan SSO; route belum diaktifkan. | Aktivasi MAIL-17 dan uji penerimaan webmail MAIL-34. |
| Kuota per mailbox, batas ukuran/rate pesan, antivirus, dan ambang kapasitas | Pengguna mendelegasikan nilai awal 11 November 2026: 1 GiB/mailbox, 25 MiB total MIME, Rspamd aktif, ClamAV nonaktif, alert disk 80%/90%. Konfirmasi 7 Desember 2026: **maksimal 100 submission per akun pada setiap jendela berjalan 60 menit**, bukan rate rata-rata dengan burst. Kuota/size/rate dan kontrol layanan sudah diterapkan serta diuji lokal; kapasitas/enforcement produksi dan alert disk belum dibuktikan. | Penyelesaian MAIL-03/19/26 dan uji produksi MAIL-32/34. |
| Provider DNS dan cara memperoleh sertifikat mail | Dikonfirmasi 11 November 2026: TLS gratis Let’s Encrypt dan renewal otomatis. Caddy untuk webmail; rencana Certbot DNS-01 dan hook reload DMS untuk mail. Credential DNS terbatas masih diperlukan. | Aktivasi MAIL-18, publikasi DKIM/PTR MAIL-04/25, deployment MAIL-29. |
| Lokasi backup di luar host, enkripsi, retensi, RPO/RTO, dan penanggung jawab | Backup setiap 14 hari; setiap snapshot disimpan dua tahun kalender sejak pembuatannya, tanpa diperpanjang backup baru (keputusan 11 November 2026). Tujuan dikonfirmasi: `202.83.121.172`, user `libra`, `/home/libra/backups`; `/home/libra/.ssh/` berada **di server backup**, bukan lokasi private key klien server mail. Template memakai Restic terenkripsi. Identitas SSH/known_hosts lokal server mail, password serta pemegang/lokasi salinan kunci pemulihan, RTO, pemilik/rute alert dan penerimaan operasional belum ditetapkan/divalidasi. Jeda normal berpotensi kehilangan sekitar 14 hari perubahan, ditambah hingga satu jam deadline check. | MAIL-06, penyelesaian MAIL-27–28, MAIL-35. |
| Kebijakan user mail: email terverifikasi, MFA, pencabutan sesi, forward/arsip/hapus setelah offboarding | Hanya user berizin `mail-user` dan mailbox kanonis yang diprovision dapat diaktifkan. PoC membuktikan JWT lama berlaku sampai expiry dan IMAP aktif perlu kick; nilai produksi tetap perlu diuji. Keputusan pengguna 7 Desember 2026: retensi/arsip/hapus/forward belum ditetapkan, wajib keputusan operator; tidak ada disposition otomatis. | MAIL-05, MAIL-09, MAIL-11, penggunaan produksi MAIL-21–23 dan MAIL-34. |
| Klien desktop/mobile | Fase awal hanya Roundcube; port 993/587 tidak dipublikasikan. | Perluasan port dan metode autentikasi klien di luar penerimaan webmail awal. |

### Urutan penerapan

Selesaikan kode dan PoC yang tidak membutuhkan secret produksi → putuskan parameter pada tabel di atas → siapkan DNS/Keycloak/backup → jalankan preflight dan backend di Ubuntu → pasang TLS dan route webmail → uji pilot, keamanan, serta restore → cutover DNS → amati layanan. Tandai item MAIL-01–37 selesai hanya setelah bukti untuk bagian kode **dan** tindakan manual yang relevan tercatat.

## Tahap 1 — Preflight lingkungan

- [x] MAIL-01 Inventaris domain, MX/provider mailbox aktif, jumlah user awal, alias, kuota, kebutuhan migrasi email, serta operator. Jika sudah ada provider, tambahkan rencana migrasi/cutover sebelum mengubah MX. Konfirmasi pengguna: belum ada email/provider aktif, tidak perlu migrasi, skala awal 1–10 mailbox, alias sederhana, dan satu operator. Penentuan kuota per mailbox ditunda ke MAIL-03 setelah kapasitas host diketahui. DNS publik yang sudah berisi MX tetap perlu diidentifikasi/dikonfirmasi sebelum perubahan.

#### Bukti awal MAIL-01 — DNS publik, 2 November 2026

Pemeriksaan DNS read-only dari WSL menemukan:

- NS domain: `adel.ns.cloudflare.com` dan `oswald.ns.cloudflare.com`.
- MX: prioritas 10 ke `mail.bteklabs.com`.
- A `mail.bteklabs.com`: `202.83.121.173`; tidak ditemukan record AAAA.
- SPF pada apex: `v=spf1 +a +mx -all`.
- DMARC: `v=DMARC1; p=quarantine; rua=mailto:admin@bteklabs.com`.
- Lookup PTR untuk `202.83.121.173` tidak mengembalikan jawaban pada saat pemeriksaan.
- Percobaan koneksi SMTP/STARTTLS dari lingkungan pemeriksaan tidak menghasilkan respons yang dapat dibaca; hasil ini tidak cukup untuk menyimpulkan layanan mati atau port 25 diblokir di server.

Kesimpulan sementara: `bteklabs.com` sudah diarahkan ke host MX, sehingga domain ini tidak boleh diperlakukan sebagai domain email baru dan MX tidak boleh diganti sebelum operator mengidentifikasi layanan yang sedang menerima email. DNS saja belum mengungkap aplikasi/provider, mailbox yang aktif, atau kebutuhan migrasinya. Tidak ada DNS yang diubah.

#### Konfirmasi pengguna MAIL-01

- Belum ada email/provider yang digunakan organisasi; tidak ada kebutuhan migrasi mailbox lama.
- Perkiraan kebutuhan awal 1–10 mailbox; alias sederhana; satu operator mengelola mailbox.
- Kuota belum diputuskan; MAIL-03 akan menetapkan nilai setelah kapasitas produksi diukur.
- Pengguna mengonfirmasi belum ada layanan/email organisasi yang aktif; MX sudah diarahkan ke IP server yang direncanakan. Pastikan listener mail belum dipakai layanan lain sebelum deployment, lalu tetapkan PTR dan verifikasi DNS pada MAIL-04.

- [x] MAIL-02 Konfirmasi hostname, IP publik statis, PTR, reputasi IP, akses inbound/outbound TCP 25, dan kebijakan provider. Pengguna mengonfirmasi `202.83.121.173` sebagai IP tujuan yang statis, inbound/outbound TCP 25 diizinkan, serta PTR dapat diatur ke `mail.bteklabs.com`. Nama provider tidak disebutkan. Record PTR aktual masih kosong dan akan dibuat/diverifikasi pada MAIL-04 sebelum layanan mail menerima trafik.

#### Bukti awal MAIL-02 — host MX saat ini, 2 November 2026

- Pengguna mengonfirmasi `202.83.121.173` sebagai IP server yang direncanakan. Hostname yang sudah tercatat sebagai MX adalah `mail.bteklabs.com`, dengan A ke IP tersebut; tidak ada AAAA dan PTR tidak ditemukan. Jangan menambah record AAAA atau mengubah MX sampai jalur IPv6/SMTP dipastikan.
- APNIC RDAP menempatkan IP dalam blok `202.83.120.0/22` yang terdaftar pada PT. Cybertechtonic Pratama; RIPEstat mengamati origin AS131745. Ini mengenali pemegang blok/rute jaringan, bukan pemilik akun server BTEK, jaminan IP statis, atau kebijakan layanan. Lihat [catatan APNIC](https://rdap.apnic.net/ip/202.83.121.173).
- Lookup PTR untuk IP menghasilkan jawaban kosong. Pengguna menyatakan PTR dapat diatur; penetapan serta propagasinya menunggu MAIL-04.
- Lookup DNSBL untuk Spamhaus ZEN dan SpamCop mengembalikan NXDOMAIN pada waktu pemeriksaan (tidak ditemukan listing pada dua sumber tersebut). Ini hanya snapshot dua daftar, bukan sertifikat reputasi atau jaminan deliverability.
- Koneksi TCP dari runner pemeriksa ke port 25, 465, 587, dan 993 gagal/timeout. Pada pemeriksaan pembanding, HTTPS ke `mail.bteklabs.com:443` dan `sso.bteklabs.com:443` berhasil, sehingga kegagalan port mail terbatas pada jalur/port yang diuji; tetap belum membuktikan aturan inbound server. Akses outbound TCP 25 dari server tidak dapat dibuktikan dari pemeriksaan eksternal ini.
- Pengguna mengonfirmasi IP statis, inbound/outbound TCP 25 diizinkan, dan PTR dapat diarahkan ke `mail.bteklabs.com`. Nama provider/host tidak disampaikan. Pengaturan aktual PTR tetap diverifikasi melalui MAIL-04; konektivitas port mail dari runner hanya bukti jalur uji dan bukan pembuktian policy provider.

- [ ] MAIL-03 Periksa kapasitas dan penggunaan CPU/RAM/disk/IOPS produksi serta pertumbuhan mailbox. Tetapkan limit service, kebijakan antivirus/Rspamd, kuota, alert disk, dan kapasitas backup berdasarkan hasil host. Pengguna mengonfirmasi host memiliki 2 core dan 4 GB RAM. Status parsial: tiga snapshot host sudah diterima dan tidak menunjukkan tekanan memori/swap aktif saat diamati; peak setelah penerapan limit baru, pertumbuhan mailbox, kuota, dan kapasitas backup masih belum diketahui. **Artefak 7 Desember 2026 selesai:** `mail/HOST-READINESS.md` menyediakan baseline, sampling read-only, worksheet peak/latency/PSI/swap/I/O/container, growth/headroom dan kapasitas backup dua tahun, serta acceptance GO/HOLD. Belum ada pengukuran produksi baru; gate operator tetap terbuka.

#### Bukti awal MAIL-03 — kapasitas dan snapshot penggunaan, 2 November 2026

- Kebutuhan awal adalah 1–10 mailbox. Pertumbuhan mailbox, kuota per akun, dan retensi backup belum diputuskan.
- Pengguna mengoreksi kapasitas server menjadi 2 core CPU dan 4 GB RAM. Angka ini adalah spesifikasi yang disampaikan, bukan hasil pengukuran penggunaan.
- Snapshot operator menunjukkan `nproc` melaporkan 4 CPU yang tersedia bagi proses (tidak membedakan core fisik dan thread), sementara Linux melaporkan total RAM 3.2 GiB. Pertahankan perbedaan antara spesifikasi yang disampaikan (2 core/4 GB) dan angka yang terlihat OS.
- Pada snapshot tersebut load average 0.37/0.44/0.36; tiga sampel `iostat` menunjukkan CPU 84.5–96.8% idle, iowait 0–0.02%, dan disk `sda` di bawah 0.3% util. Ini menunjukkan beban rendah selama beberapa detik pengukuran, bukan kapasitas puncak atau IOPS jangka panjang.
- `free -h` melaporkan RAM 3.2 GiB total, 1.8 GiB used, 311 MiB free, 1.4 GiB buff/cache, dan 1.5 GiB available. Swap 2 GiB tersedia dengan sekitar 459 MiB terpakai. Pemakaian swap tidak membuktikan tekanan aktif; PSI dan laju swap baru diukur pada snapshot lanjutan di bawah.
- Root filesystem ext4 berukuran 98 GiB dengan 76 GiB tersedia (19% terpakai); inode terpakai 8%. Disk virtual `sda` berukuran 250 GB, tetapi LV/filesystem yang terlihat hanya 98 GiB. Sampel I/O sangat ringan; pantau pertumbuhan email, log, dan backup karena data mail bertambah menetap.
- `docker stats` pada snapshot menjumlahkan sekitar 942 MiB pemakaian tujuh container aktif: app 80 MiB, worker 28 MiB, PostgreSQL aplikasi 30 MiB, Caddy 22 MiB, Keycloak 625 MiB, PostgreSQL Keycloak 32 MiB, dan RustFS 125 MiB. Ini satu snapshot, bukan peak.
- Snapshot lanjutan: PSI memory `some` avg10/avg60 0.00 dan avg300 0.03; `full` seluruhnya 0.00. Dalam 10 detik `vmstat`, `swpd` stabil sekitar 469584 KiB, swap-in 0, swap-out 0 pada 9 dari 10 sampel dan 2 KiB/s pada satu sampel. CPU idle 90–100% dan I/O wait 0%. Tidak terlihat tekanan memori atau swap aktif selama interval pendek ini; nilai PSI total bersifat kumulatif sejak boot.
- Pemeriksaan `journalctl -k --since '7 days ago'` tidak menghasilkan baris OOM yang cocok dengan pola pencarian. Ini tidak menggantikan pemantauan setelah container baru berjalan.
- `docker stats` lanjutan tetap menunjukkan pemakaian container sekitar 942 MiB; Keycloak 624 MiB, app 80 MiB, worker 28 MiB, PostgreSQL aplikasi 30 MiB, Caddy 22 MiB, PostgreSQL Keycloak 31 MiB, RustFS 125 MiB. Batas container tetap lama (Keycloak 2 GiB, Caddy 256 MiB, PostgreSQL Keycloak 1 GiB), jadi deployment infra dengan Compose baru belum terjadi.
- `df` lanjutan konsisten dengan sampel sebelumnya: filesystem 98 GiB, 18 GiB terpakai, 76 GiB tersedia, 19% penuh.
- Pengukuran ulang berikutnya kembali menunjukkan PSI memory avg10/avg60/avg300 `some` dan `full` semuanya 0.00. `vmstat` 10 detik menunjukkan `swpd` stabil 469584 KiB, swap-in nol, dan swap-out nol kecuali satu sampel 2 KiB/s. CPU idle 87–100%, I/O wait 0%; run queue mencapai 6 pada sampel terakhir, tanpa antrean I/O.
- Pada pengukuran ulang ini, pemakaian container berjumlah sekitar 945 MiB; Keycloak 624 MiB. Batas masih sama dengan konfigurasi lama (Keycloak 2 GiB, Caddy 256 MiB, PostgreSQL Keycloak 1 GiB, RustFS 1 GiB). Tidak ada baris OOM yang cocok pada pemeriksaan tujuh hari, dan filesystem tetap 76 GiB tersedia (19% terpakai).
- Nilai limit pada `docker stats` masih nilai sebelum tuning (misalnya Keycloak 2 GiB dan RustFS 1 GiB). Perubahan di `btek-infra/compose.yaml` belum diterapkan ke container berjalan; setelah deploy, periksa limit aktual, restart/OOM, memory PSI, dan swap-in/out.
- Sebelum tuning, `btek-infra/compose.yaml` memberi batas maksimum RAM container: Caddy 256 MiB, PostgreSQL Keycloak 1 GiB, Keycloak 2 GiB, dan RustFS 1 GiB; total sekitar 4.25 GiB.
- Compose infra sudah dituning untuk host kecil: Caddy 128 MiB/0.25 CPU, PostgreSQL Keycloak 512 MiB/0.25 CPU, Keycloak 1 GiB/0.75 CPU, dan RustFS 1 GiB/0.5 CPU. Heap Keycloak dibatasi ke 55% RAM container dengan initial heap 15%. Total batas infra sekarang 2.625 GiB dan 1.75 CPU. Ini perubahan batas konfigurasi, bukan hasil ukur pemakaian aktual.
- `btek-docs-app/compose.production.yaml` memberi batas maksimum: app 1.5 GiB, worker 256 MiB, dan PostgreSQL aplikasi 1 GiB; total sekitar 2.75 GiB. Sebelum tuning infra, batas gabungan kedua Compose sekitar 7 GiB; angka ini belum termasuk DMS/Roundcube, host OS, proses lain, dan container lain. Batas maksimum bukan penggunaan aktual atau reservasi RAM.
- Dokumentasi DMS saat ini merekomendasikan 1 vCore, RAM 2 GiB, dan swap tersedia; minimum 512 MiB hanya jika komponen berat seperti ClamAV dihindari. Dokumentasi yang sama menyebut ClamAV memakai sekitar 850 MiB untuk signature dan dapat membutuhkan host 3 GiB bila swap tidak tersedia. Karena itu Rspamd menjadi kandidat filter spam awal dan ClamAV tetap menunggu pengukuran kapasitas. Lihat [FAQ DMS](https://docker-mailserver.github.io/docker-mailserver/latest/faq/) dan [panduan Rspamd DMS](https://docker-mailserver.github.io/docker-mailserver/latest/config/security/rspamd/).
- Profil awal mail yang disesuaikan dengan snapshot: DMS `mem_limit: 1g`, `cpus: 1.0`, Rspamd aktif dan ClamAV nonaktif; Roundcube `mem_limit: 192m`, `cpus: 0.2`, SQLite persisten. Plafon gabungan sekitar 1.19 GiB dan 1.2 CPU. Ini tetap di bawah rekomendasi DMS 2 GiB; DMS mendokumentasikan minimum 512 MiB bila komponen berat seperti ClamAV tidak digunakan. Profil ini kandidat pilot kecil, perlu validasi OOM/memory pressure serta beban kirim/terima, dan perlu verifikasi bahwa container dapat memakai swap sesuai kebutuhan DMS.
- Setelah tuning infra, plafon teoretis infra + aplikasi + profil mail sekitar 6.56 GiB, sebelum host OS/proses lain; CPU caps infra + mail berjumlah 2.95 CPU, sementara aplikasi belum diberi CPU caps. Batas bukan reservasi atau penggunaan aktual. Snapshot menunjukkan container memakai sekitar 942 MiB dan host melaporkan 1.5 GiB available, sehingga mail tampak mungkin untuk pilot ringan tetapi ruang puncak terbatas. Jika terjadi memory pressure, OOM, atau swap aktif berkelanjutan, pindahkan mail atau tambah RAM.
- Keycloak dibatasi 1 GiB dan PostgreSQL Keycloak 512 MiB; pemakaian Keycloak yang terukur sekitar 625 MiB pada satu snapshot. Keycloak menyarankan 2 GiB untuk deployment produksi kecil, sehingga batas 1 GiB merupakan pilihan ketat berbasis keterbatasan host dan harus dipantau untuk OOM/GC. RustFS tetap 1 GiB sesuai konfigurasi saat ini. Pantau healthcheck, restart/OOM, memory, dan CPU throttling setelah perubahan diterapkan.
- Upaya SSH read-only langsung ke `deploy-apps@202.83.121.173` sebelumnya ditolak (`Permission denied (publickey,password)`). Operator kemudian menjalankan diagnostik host dan membagikan hasil yang diringkas di atas. Rahasia deployment tidak dibaca atau ditampilkan.

Sebelum pilot mail dan setelah menerapkan Compose infra, ukur pemakaian peak serta ulangi pemeriksaan OOM dan batas container:

```sh
printf '\nMEMORY PRESSURE\n'; cat /proc/pressure/memory; vmstat 1 10
printf '\nCURRENT CONTAINER LIMITS/USAGE\n'; docker stats --no-stream --format 'table {{.Name}}\t{{.CPUPerc}}\t{{.MemUsage}}\t{{.MemPerc}}'
printf '\nRECENT OOM EVENTS\n'; journalctl -k --since '7 days ago' | grep -iE 'out of memory|oom-kill|killed process'
printf '\nDISK\n'; df -hT /var/lib/docker /opt/infra /opt/apps
```

Hapus path yang tidak ada pada host. Jangan memasang paket hanya untuk checklist ini.
- [ ] MAIL-04 Tetapkan A/MX/PTR yang konsisten. Aktifkan AAAA hanya jika IPv6 beserta PTR, firewall, dan outbound benar-benar siap. Host mail memakai DNS langsung; proxy HTTP/CDN tidak menangani SMTP/IMAP. Audit DNS publik melalui DNS-over-HTTPS, 2 November 2026: `mail.bteklabs.com A` dan apex `bteklabs.com A` sama-sama `202.83.121.173`; MX `10 mail.bteklabs.com`; AAAA tidak ada. PTR `173.121.83.202.in-addr.arpa` mengembalikan NXDOMAIN. SPF adalah `v=spf1 +a +mx -all`; DMARC adalah `p=quarantine` dengan laporan ke `admin@bteklabs.com`. PTR belum diatur dan alamat laporan DMARC perlu diarahkan ke mailbox/alias yang dipantau sebelum cutover. Belum ada perubahan DNS.
- [ ] MAIL-05 Periksa realm btek eksisting, discovery HTTPS, user/claim email, verifikasi kepemilikan email, hak admin provisioning, serta kebijakan MFA. Jangan membaca/menyalin secret produksi ke dokumen. Discovery publik `https://sso.bteklabs.com/realms/btek/.well-known/openid-configuration` berhasil; issuer dan endpoint OIDC sesuai realm `btek`, scope `openid/email/profile` tersedia, dan `S256` didukung. Metadata discovery menyatakan dukungan pada tingkat realm, bukan konfigurasi client. Template btek-docs menunjukkan client confidential `btek-docs-app`, Authorization Code aktif, implicit/direct grants/service account nonaktif, PKCE S256, pendaftaran user nonaktif, login email aktif, dan reset password nonaktif. Template tidak menetapkan MFA atau `verifyEmail`; status aktual user, email terverifikasi, role, MFA, dan izin admin belum diperiksa di Admin Console. Script btek-docs mengelola sebagian pengaturan realm global dan client miliknya, sehingga provisioning mail harus hanya menambah resource mail.
- [ ] MAIL-06 Tetapkan lokasi backup terpisah, retensi, RPO/RTO yang diterima, dan penanggung jawab respons insiden. Inventaris repo: `scripts/backup.sh` infra membuat dump PostgreSQL Keycloak dan arsip RustFS secara manual ke direktori lokal `backups/`, tanpa enkripsi/retensi/off-site otomatis; README meminta operator memindahkan backup terenkripsi secara terpisah. Repo btek-docs juga memiliki prosedur backup PostgreSQL/RustFS terpisah. Belum ada prosedur backup mail atau keputusan lokasi, enkripsi otomatis, retensi, RPO/RTO, dan operator respons.

**Gate:** tersedia catatan input produksi dan jalur penerimaan/pengiriman yang bisa digunakan. Preflight yang gagal menahan publikasi mail.

## Tahap 2 — Pembuktian SSO sebelum membangun deployment lengkap

Dokumentasi DMS masih menyatakan panduan OAuth sebagai WIP dan contoh resminya memakai Authentik. Kompatibilitas Keycloak perlu dibuktikan pada versi image yang akan dipakai.

- [x] MAIL-07 Jalankan DMS/Roundcube terisolasi dengan akun uji dan client uji Keycloak. Catat versi/digest, Dovecot yang terbundel, dan mekanisme SASL yang tersedia. PoC berada di `/tmp/btek-mail-poc`, bukan deployment produksi; rincian dan batas uji dicatat di bawah.
- [ ] MAIL-08 Daftarkan client confidential, Authorization Code Flow, callback persis `https://webmail.bteklabs.com/index.php/login/oauth` untuk produksi dan callback uji terpisah. Nonaktifkan wildcard redirect, implicit flow, direct grants, dan service-account grants yang tidak dipakai. Gunakan PKCE S256 jika didukung versi Roundcube terpilih; catat kemampuan sebenarnya sebelum mewajibkannya di Keycloak.
- [ ] MAIL-09 Konfigurasikan scope minimum `openid email profile`, client authentication yang kompatibel dengan Roundcube, serta mapping identitas kanonis ke email mailbox. Email harus unik, terverifikasi, dan perubahan alamat dikelola admin agar pengguna tidak mengalihkan login ke mailbox lain.
- [x] MAIL-10 Buktikan DMS memvalidasi access token Keycloak. Mulai dari mekanisme UserInfo yang didokumentasikan DMS; bila perlu introspection RFC 7662, gunakan konfigurasi Dovecot sesuai versi dan credential client tersendiri. Endpoint `/userinfo` dan `/token/introspect` memiliki kontrak berbeda; jangan hanya menukar URL tanpa membuktikan response dan autentikasinya. PoC membuktikan token valid diterima Dovecot melalui UserInfo, sementara token palsu ditolak; juga membuktikan jalur validasi JWT lokal Dovecot.
- [ ] MAIL-11 Terapkan otorisasi `mail-user` dan pembatasan token dari client/audience mail. Buktikan role/policy tersebut benar-benar ditegakkan pada jalur login/token dan Dovecot, bukan sekadar ditambahkan sebagai claim. Token client btek-docs, user tanpa izin mail, token kedaluwarsa, identitas tidak cocok, dan user tanpa mailbox harus ditolak. Jika konfigurasi bawaan belum dapat menegakkannya, selesaikan mapping/policy validator yang didukung sebelum melanjutkan. PoC sudah membuktikan role tanpa izin dan client selain Roundcube ditolak dengan mapper role serta validasi JWT lokal Dovecot; masih perlu diterapkan aman pada realm `btek` dan menguji kasus penolakan lain serta regresi client btek-docs.
- [x] MAIL-12 Buktikan login SSO, buka inbox, kirim melalui SMTP OAuth, dan refresh access token. Uji logout lokal, logout Keycloak, disable user, pencabutan role, dan Keycloak tidak tersedia. Ukur masa cache/token serta sesi IMAP yang sudah aktif; tentukan batas pencabutan akses dan prosedur pemutusan sesi. Jangan menjanjikan logout seketika tanpa hasil uji. **Selesai pada PoC lokal terisolasi, 6 Desember 2026:** login Code+PKCE, inbox, SMTP OAuth langsung dan melalui form Roundcube, refresh otomatis, CSRF/logout, role/disable/logout Keycloak, serta outage/recovery lulus. Token uji 45 detik, refresh Roundcube jatuh tempo 35 detik dan teramati 36 detik; auth cache Dovecot nonaktif. JWT lama masih diterima sebelum expiry; sesi IMAP aktif bertahan melampaui expiry sampai `doveadm kick`. Prosedur pemutusan dan batasnya ada di `mail/README.md`. Rincian run serta batas produksi dicatat di bagian pelaksanaan MAIL-12/31; matriks produksi tetap MAIL-34.

### Bukti PoC lokal — 2 November 2026

- Stack disposable memakai `ghcr.io/docker-mailserver/docker-mailserver:16.0.1` (`sha256:d0fe7668defe157aad57ea31b1707ad1e2fb57d7a91bdf17cbdf876549946c86`), Roundcube `1.7.5-apache` (`sha256:a6ef4cff166b5e2056238bb400ca84210bd796c83d859495ab67e60101ff2c55`), dan Keycloak `26.8.1` (`sha256:3f3c5f8e03c614774b4bd9173b88391fefa4153bfc010d8012d59ad825377332`). Image DMS memuat Dovecot `2.4.1-4 (7d8c0e5759)` dengan SASL `XOAUTH2` dan `OAUTHBEARER`.
- Hanya Keycloak dan Roundcube yang bind ke loopback host (`127.0.0.1:18080` dan `127.0.0.1:18088`); DMS tidak mempublikasikan port host. Semua container dan secret PoC terpisah dari produksi. Tidak ada perubahan DNS atau Keycloak produksi.
- Roundcube generic OAuth menyelesaikan Authorization Code Flow dengan PKCE S256 dan callback uji `http://127.0.0.1:18088/index.php/login/oauth`; halaman akhir menunjukkan Inbox. Pengujian memakai simulasi browser HTTP lokal. Karena cookie Keycloak bertanda `Secure`, harness Requests meneruskan cookie hanya pada loopback; ini bukan pengganti uji browser produksi melalui HTTPS.
- Siklus token pada realm lokal: refresh token diterima (`200`); setelah claim role `mail_access=mail-user` dicabut, refresh tetap berhasil tetapi access token baru tidak membawa claim tersebut; refresh token ditolak (`400`) setelah endpoint logout OIDC (`204`); refresh untuk user yang dinonaktifkan ditolak (`400`). User dan role dipulihkan setelah skenario. Ini menunjukkan role baru berlaku pada token baru; token lama dan sesi IMAP aktif tidak otomatis dicabut oleh perubahan role.
- Saat Keycloak lokal dihentikan, Dovecot menerima access token yang sudah diterbitkan melalui IMAP XOAUTH2 dengan TLS dan verifikasi CA/hostname aktif; refresh token tidak dapat diperbarui karena endpoint Keycloak tidak tersedia. Jadi akses token yang masih berlaku tetap dapat dipakai selama outage sampai masa berlakunya habis. Uji ini tidak mengukur batas waktu atau perilaku refresh otomatis Roundcube.
- Permintaan langsung ke endpoint logout Roundcube tanpa token CSRF dibalas `403`; logout lokal UI belum dinyatakan berhasil. Logout OIDC diuji pada endpoint Keycloak, bukan bukti bahwa tombol logout Roundcube mengakhiri sesi SSO Keycloak.
- Token diuji terhadap IMAP TLS dan SMTP submission STARTTLS dengan CA lokal yang dipercaya dan verifikasi peer aktif. Dovecot menerima token Keycloak; SMTP menerima satu email lokal dengan respons `250`. Setelah mekanisme Dovecot dibatasi ke `oauthbearer xoauth2`, login dengan password mailbox ditolak. Tidak ada pemeriksaan TLS yang dimatikan.
- Konfigurasi dasar UserInfo DMS menerima user yang memiliki mailbox meski tidak memiliki role `mail-user`, dan menerima token valid dari client Keycloak lain. Jadi UserInfo saja tidak menegakkan role atau client/audience. Token palsu ditolak.
- Policy berhasil diuji di PoC dengan mapper role Keycloak yang mengeluarkan claim datar `mail_access=mail-user`, `active_attribute=mail_access`/`active_value=mail-user`, serta validasi JWT lokal Dovecot. Dovecot hanya diberi public key untuk authorized party `roundcube-poc` di path dictionary `/etc/dovecot/keys/<azp>/<alg>/<kid>`; Keycloak token tanpa role dan token dari client lain ditolak. Access token PoC awalnya tidak memiliki `sub`; mapper subject Keycloak perlu ditambahkan sebelum validasi lokal berhasil.
- PoC memodifikasi scope `roles` hanya pada realm uji dan menulis config/key runtime ke container disposable. Produksi harus memakai client scope khusus mail yang hanya ditautkan ke client mail, provisioning terbatas, berkas key persisten, validasi HTTPS issuer, dan prosedur rotasi JWKS/key. Endpoint Keycloak antar-container PoC menggunakan HTTP pada network lokal; endpoint produksi harus HTTPS dengan verifikasi sertifikat.
- Rujukan teknis: [DMS OAuth2/OIDC](https://docker-mailserver.github.io/docker-mailserver/latest/config/account-management/supplementary/oauth2/), [Dovecot OAuth2 dan validasi lokal](https://doc.dovecot.org/2.4.1/core/config/auth/databases/oauth2.html), serta [Roundcube OAuth](https://github.com/roundcube/roundcubemail/wiki/Configuration%3A-OAuth2).

**Gate:** pembacaan dan pengiriman memakai OAuth berhasil, penolakan akses yang salah terbukti, dan tidak diperlukan password mailbox pengguna atau pelonggaran pemeriksaan TLS.

## Tahap 3 — Stack dan ingress

- [x] MAIL-13 Tulis Compose project `mail/` dengan DMS, Roundcube, volume terpisah untuk mail/state/log/SQLite, serta batas awal 1 CPU/1 GiB untuk DMS dan 0,2 CPU/192 MiB untuk Roundcube. `docker compose --env-file .env.example -f compose.yaml config --quiet` lulus dan hasil render memuat service `mailserver`/`roundcube`; base Compose repository kini sudah dijalankan dengan override terisolasi pada MAIL-31 (6 Desember 2026), belum sebagai deployment produksi. Ownership runtime, backup, dan restore tetap diperiksa pada MAIL-27/31/35.
- [x] MAIL-14 Pakai image resmi Roundcube yang dipin dengan digest, SQLite persisten, referensi secret enkripsi sesi, HTTPS, dan healthcheck TCP. Secret asli serta pemeriksaan kesiapan aplikasi saat runtime termasuk MAIL-31; pemulihan secret termasuk MAIL-27/28.
- [x] MAIL-15 Konfigurasikan network `mail` terpisah dan alias `btek-mail-roundcube` pada network `proxy`. DMS tidak bergabung ke `proxy`; Roundcube memakai alias internal `mail.bteklabs.com` yang cocok dengan nama sertifikat. Resolusi DNS/egress dan akses HTTPS issuer pada host tujuan diuji di MAIL-31.
- [x] MAIL-16 Konfigurasikan host IMAP/SMTP tetap `mail.bteklabs.com`, verifikasi TLS, issuer HTTPS Keycloak, dan redirect SSO Roundcube berdasarkan PoC. Penyediaan sertifikat dan route Caddy termasuk MAIL-17/18; uji login produksi termasuk MAIL-34.
- [ ] MAIL-17 Tambahkan route Caddy dan variable WEBMAIL_PUBLIC_URL. Terapkan dalam dua langkah: backend mail siap lebih dahulu, kemudian reload Caddy tervalidasi. Putuskan apakah webmail publik atau dibatasi VPN/IP berdasarkan kebutuhan pengguna. **Artefak dan uji lokal selesai, 7 Desember 2026:** pilihan publik HTTPS+SSO telah dikonfirmasi; site webmail asli Caddy, alias backend, Compose/env dan preservasi variable workflow divalidasi. Runbook dua tahap di mail/README.md mencakup readiness backend dan validate/reload ingress. Aktivasi DNS/TLS/route pada host produksi belum dijalankan.
- [ ] MAIL-18 Sediakan sertifikat publik valid untuk SMTP/IMAP dengan ACME terpisah yang memakai DNS-01 credential terbatas. Sediakan hook atomik untuk memasang fullchain/private key dan reload DMS setelah renewal. Jangan bergantung pada layout internal storage Caddy. HTTP-01 hanya dipilih jika rutenya dikoordinasikan dengan Caddy. **Helper dan uji lokal selesai, 7 Desember 2026:** verifikasi chain/hostname, sisa validity 24 jam, pasangan key, lock concurrent install dan atomic pointer lulus. Hook merestart DMS fixture sungguhan; fingerprint IMAPS berubah dan probe SMTP/IMAPS membuktikan keduanya menyajikan cert baru yang sama. Credential DNS, issuance/renewal timer ACME publik dan verifikasi produksi tetap gate operator.
- [ ] MAIL-19 Aktifkan Rspamd, kebijakan antispam/antivirus sesuai kapasitas, pembatasan rate/ukuran pesan, kuota, log rotation, healthcheck, dan anti-spoofing. Gunakan capability DMS yang memang dibutuhkan; jangan menyalin hardening service web yang bisa merusak daemon mail. **Kode dan enforcement lokal selesai, 7 Desember 2026:** Rspamd/Redis aktif, ClamAV tetap nonaktif, strict rolling-window 100/60 menit per SASL account, counter AOF persisten, fail-closed, 25 MiB/quota, log/resource/health dan envelope anti-spoof diuji nyata. Peak host, alert disk/queue, kebijakan operasi dan penerapan produksi tetap MAIL-03/26 serta antrean B.

## Tahap 4 — Identitas dan lifecycle mailbox

- [ ] MAIL-20 Buat provisioning client mail yang aman diulang: hanya resource milik mail, tidak membuat/reset realm btek, tidak merotasi secret tanpa instruksi, dan tidak menghapus client/user lain. Gunakan credential provisioning terbatas; jangan simpan admin bootstrap Keycloak dalam container Roundcube. **Kode dan uji lokal selesai, 6 Desember 2026:** CLI idempotent, dedicated mapper/role scope, role repair dengan token FGAP terbatas, pelestarian secret dan UUID, serta penolakan perubahan di luar client mail sudah terbukti. Runbook `mail/keycloak/README.md` memisahkan bootstrap scope bersama/FGAP oleh operator. Gate ini belum dicentang penuh karena penyiapan principal dan penerapan pada realm produksi di antrean C belum dijalankan.
- [ ] MAIL-21 Dokumentasikan onboarding: pastikan user Keycloak dan email terverifikasi, provision mailbox/kuota/alias melalui CLI resmi, lalu aktifkan hak mail. Jangan memberikan hak hanya karena alamat memakai domain organisasi. **Runbook dan rehearsal lokal selesai, 7 Desember 2026:** verifikasi UUID/email unik dan tidak dapat diedit user, akun FILE kanonis, kuota 1 GiB dengan observasi Dovecot, alias dan izin sender terpisah, serta pemberian role mail paling akhir. Akun pilot nyata/aktivasi produksi B/C dan kebijakan operator masih terbuka.
- [ ] MAIL-22 Dokumentasikan offboarding: cabut hak/token/sesi, blok akses mail, atur penerimaan/forward sesuai kebijakan retensi, lalu arsip/hapus hanya setelah keputusan operator. Disable user Keycloak tidak otomatis menghapus mailbox atau menghentikan incoming mail. **Runbook dan rehearsal lokal selesai, 7 Desember 2026:** revoke role/sesi, tunggu expiry JWT, putus IMAP/SMTP, dan pastikan pesan tetap ada. Kebijakan retensi/arsip/hapus/forward dinyatakan UNSET oleh pengguna; akses boleh dicabut sambil mempertahankan data/routing, tetapi disposition akun nyata tetap wajib keputusan operator.
- [ ] MAIL-23 Kelola perubahan email kanonis dan alias tanpa membuat dua identitas mengakses mailbox yang sama tanpa sengaja. Pisahkan alias penerimaan dengan identitas login dan izin pengiriman. **Runbook dan rehearsal lokal selesai, 7 Desember 2026:** alias OAuth/send-as diuji, receive-only envelope diterapkan dengan deny map dan recreate DMS native, serta perubahan kanonis bertahap memakai UUID SSO yang sama, target kosong, SMTP pause, copy mail, keep-data retirement dan alias lokal yang disetujui untuk fixture. Migrasi/penanganan data akun nyata, state Roundcube, backup/restore dan kebijakan disposition produksi tetap gate operator.
- [ ] MAIL-24 Jalankan ulang provisioning btek-docs dan mail bergantian; buktikan kedua client tetap benar dan login btek-docs tidak berubah. Catat pengaturan realm global yang masih dikelola script btek-docs agar perubahan antarrepo tidak saling menimpa. **Regresi lokal selesai, 6 Desember 2026:** dua putaran Docs → mail lulus terhadap Keycloak disposable dengan handler auth btek-docs asli; login/role/cookie Secure tetap valid. Login Roundcube dan SMTP OAuth memakai client hasil provisioning juga lulus, kemudian login Docs diuji lagi. Lima field realm milik provisioning Docs dicatat di runbook dan bukti di bawah. Gate produksi B/C tetap terbuka sampai diulang pada deployment sebenarnya.

## Tahap 5 — DNS, pengiriman, dan operasi

- [ ] MAIL-25 Buat DKIM dan publikasikan SPF/DKIM/DMARC sesuai seluruh sumber pengiriman sah. Mulai DMARC monitoring lalu naikkan enforcement setelah laporan diperiksa; inventaris SPF yang sudah ada agar tidak membuat beberapa record SPF.
- [ ] MAIL-26 Siapkan postmaster/abuse, envelope sender/bounce handling, serta monitoring queue, penolakan SMTP, spam, kapasitas disk, sertifikat, backup, dan kegagalan SSO. **Artefak dan rehearsal lokal tersedia:** `mail/scripts/mail-monitor.py`, alias receive-only pada helper operasi, timer dan rules Prometheus. Mailbox operasional/penerima alert, pengiriman alert nyata, DSN eksternal dan threshold produksi tetap gate operator; MTA-STS/TLS-RPT ditunda sampai DNS/TLS stabil.
- [ ] MAIL-27 Buat backup konsisten untuk mail-data, mail-state, konfigurasi akun/alias, DKIM/TLS yang diperlukan, file SQLite Roundcube, dan secret pemulihan. **Script tersedia:** helper Restic terenkripsi, stop Roundcube/DMS, snapshot mount aktual, lalu `up -d --no-deps` dengan resume pada kegagalan. Lock TLS dan koordinasi writer admin dijelaskan di runbook. Backup Keycloak eksisting tetap oleh operasi infra. Snapshot produksi dan window downtime belum diterima.
- [ ] MAIL-28 Enkripsi backup, simpan di luar host, tetapkan retensi, dan uji restore ke project/volume baru di host terisolasi. **Template/rehearsal lokal tersedia:** retensi dua tahun per snapshot dan restore terverifikasi pada volume baru, tanpa start/port/egress otomatis. Tujuan SFTP sudah terisi; credential klien, escrow kunci, RTO dan alert wajib diisi. Backup off-host dan host-loss recovery produksi belum dijalankan.
- [ ] MAIL-29 Tambahkan workflow deploy-mail dengan secret/variable production yang terpisah, concurrency, preflight Compose/secret/file, pengiriman seluruh artefak, dan healthcheck. **Kode dan validasi lokal selesai:** workflow `deploy-mail.yml` memakai environment `mail-production`, input `MAIL_*`, tag `mail-v*`, concurrency sendiri; helper menjaga runtime/volume, menyimpan checkpoint kode/env dan memeriksa health/SQLite. Variable Caddy webmail pada workflow infra sudah ada dan preservasinya diuji. Aktivasi environment/input GitHub, eksekusi SSH serta backend/pilot produksi tetap antrean B, sehingga item utama tetap terbuka.
- [x] MAIL-30 Dokumentasikan upgrade image, pembacaan breaking changes Dovecot/Roundcube, rotasi client secret, renewal TLS, serta pemantauan harian di `mail/DEPLOY-OPERATIONS.md`. Runbook mencakup checkpoint rollback hanya untuk schema kompatibel, restore volume baru jika tidak kompatibel, rotasi client mail/DES/JWKS/SSH/backup dan gate operator. Helper recreate hanya mengelola kode statis; akun/alias/DKIM dinamis dan volume tidak ditimpa template. Pelaksanaan upgrade/rotasi nyata bukan bagian bukti lokal ini.

## Tahap 6 — Penerimaan dan cutover

- [x] MAIL-31 Jalankan pemeriksaan Compose dan Caddy serta uji keterjangkauan network pada lingkungan terisolasi. Bedakan hasil validasi konfigurasi dari bukti runtime. **Selesai untuk lingkungan WSL terisolasi, 6 Desember 2026:** Compose infra/mail dan Caddy produksi tervalidasi; base Compose mail dijalankan dengan override resource, TLS, dan realm khusus uji. Susunan network runtime, Roundcube ke issuer HTTPS/DMS IMAPS, dan egress DNS/HTTPS DMS lulus. Ini bukan bukti port/firewall/DNS/egress SMTP pada server Ubuntu tujuan; pekerjaan manual antrean B tetap terbuka.
- [ ] MAIL-32 Uji kirim/terima dengan penyedia eksternal (misalnya Gmail dan Outlook), balasan, lampiran, bounce, alias, kuota, dan alignment SPF/DKIM/DMARC. Delivery berhasil tidak otomatis menjamin masuk inbox; periksa lokasi serta header pesan.
- [ ] MAIL-33 Buktikan open relay ditolak: pengirim eksternal tanpa autentikasi hanya dapat mengirim ke domain yang dilayani; relay ke domain luar wajib autentikasi/otorisasi. Uji juga pengiriman sebagai alamat pengguna lain ditolak kecuali diberi izin.
- [ ] MAIL-34 Ulangi matriks SSO tahap 2 pada hostname/sertifikat produksi, termasuk refresh, disable user, role, audience, serta kegagalan Keycloak. Periksa log tidak memuat bearer token atau password.
- [ ] MAIL-35 Uji restart/recreate mail tanpa kehilangan data dan tanpa restart Keycloak/RustFS/app; deploy infra berikutnya mempertahankan konfigurasi mail. Jalankan latihan restore sebelum menerima mail penting.
- [ ] MAIL-36 Siapkan TTL dan catat nilai DNS awal sebelum cutover. Buka backend dan TLS lebih dahulu, uji akun pilot, lalu ubah MX sesuai rencana migrasi bila diperlukan. Rekonsiliasi mail yang mungkin masih menuju provider lama selama propagasi.
- [ ] MAIL-37 Amati error/queue/SSO/delivery setelah cutover. Catat versi, timestamp, hasil uji, referensi log yang sudah disanitasi, operator, serta setiap pengecualian yang diterima pada checklist ini.

## Rollback

- Sebelum cutover MX: nonaktifkan route webmail atau kembalikan Caddyfile sebelumnya, dan hentikan project mail tanpa menghapus volume. Pertahankan state untuk diagnosis.
- Setelah menerima email: lindungi mailbox serta queue yang baru terbentuk. Kembalikan MX hanya bila provider lama masih menerima email dan lakukan rekonsiliasi pesan kedua sisi; perubahan DNS tidak memindahkan email yang sudah diterima.
- Rollback image hanya bila format state/schema kompatibel. Bila tidak, pulihkan backup teruji ke lingkungan baru dan rekonsiliasi pesan setelah snapshot sebelum mengalihkan layanan. Jangan menghapus volume atau menimpa state produksi untuk mencoba downgrade.
- Kegagalan integrasi SSO ditangani dengan menahan akses webmail sambil memperbaiki client/validator. Jangan membuat fallback password bersama atau mematikan verifikasi token/TLS untuk memulihkan akses.

## Input yang sudah dikonfirmasi

- Belum ada provider/mailbox organisasi yang perlu dimigrasikan. Kebutuhan awal 1–10 mailbox, alias sederhana, satu operator.
- IP tujuan `202.83.121.173` dinyatakan statis; inbound/outbound TCP 25 diizinkan; PTR dapat disetel, tetapi record aktual belum ada.
- Host disebut 2 core/4 GB oleh pengguna. Snapshot OS menunjukkan 3,2 GiB RAM dan belum menunjukkan tekanan aktif saat idle; peak setelah stack mail berjalan belum diukur.
- Compose project `btek-mail` dan PoC OAuth lokal tersedia. Belum ada bukti aktivasi client Keycloak mail, sertifikat publik, route webmail, backup mail, atau uji pengiriman pada produksi; artefak dan bukti lokal dicatat pada bagian pelaksanaan terkait.

Keputusan yang masih terbuka dan item yang dipengaruhinya tercantum pada **Antrean kerja setelah Compose mail → Menunggu keputusan operator**. Jangan membuka gate produksi berdasarkan default perencanaan saja.

### Keputusan tambahan — 11 November 2026

- [x] Catat keputusan akses publik, Let’s Encrypt, delegasi default kuota/limit, dan backup dua mingguan dengan penyimpanan dua tahun pada tabel di atas.
- [x] Konfirmasi dasar perhitungan retensi: setiap backup disimpan dua tahun sejak dibuat, sesuai pilihan pengguna pada 11 November 2026.
- [ ] Tetapkan kebijakan akun: email terverifikasi, MFA, pemberian role, pencabutan sesi, serta forward/arsip/hapus saat offboarding. Penjelasan kepada pengguna belum berarti persetujuan kebijakan.

Keputusan ini belum diterapkan pada runtime dan tidak menyelesaikan gate implementasi MAIL terkait.

## Kriteria selesai

Seluruh gate MAIL-01–MAIL-37 terpenuhi atau pengecualian operasionalnya diputuskan dan didokumentasikan. Pengguna berizin dapat login melalui Keycloak eksisting, membuka mailbox, dan mengirim/ menerima email; token/identitas tidak sah ditolak. Delivery, DNS, TLS renewal, persistence, backup/restore, dan rollback terbukti. Deployment mail memiliki siklus sendiri, dan provisioning/release btek-docs tetap berfungsi.

## Referensi resmi

- [Docker Mailserver: OAuth2/OIDC dan provisioning akun](https://docker-mailserver.github.io/docker-mailserver/latest/config/account-management/supplementary/oauth2/).
- [Roundcube: konfigurasi OAuth2](https://github.com/roundcube/roundcubemail/wiki/Configuration%3A-OAuth2).
- [Roundcube: image Docker dan konfigurasi persisten](https://github.com/roundcube/roundcubemail-docker).
- [Keycloak: OIDC endpoints dan alur authorization code](https://www.keycloak.org/securing-apps/oidc-layers).

Gunakan dokumentasi versi yang cocok dengan image terpilih ketika implementasi; URL `latest` dan wiki dapat berubah.

## Pelaksanaan keputusan — 11 November 2026

- [x] Siapkan route webmail publik HTTPS dan pertahankan variabelnya dalam deploy infra. Aktivasi produksi setelah backend siap.
- [x] Terapkan default kuota 1 GiB dan ukuran pesan 25 MiB pada DMS/Roundcube.
- [x] Siapkan helper instalasi/renewal sertifikat Let’s Encrypt melalui Certbot DNS-01.
- [x] Validasi Compose, Caddy, PHP dan helper sertifikat secara lokal.
- [x] Terapkan batas 100 pesan/jam per akun setelah konfigurasi Rspamd terbukti. Diselesaikan pada kode dan fixture 7 Desember 2026 sebagai strict rolling 60 menit per akun, sesuai konfirmasi pengguna; aktivasi produksi tetap terbuka.
- [ ] Implementasikan backup setiap 14 hari dengan retensi dua tahun per snapshot setelah tujuan luar host dan credential dipilih.

Bukti lokal 11 November 2026: Compose infra dan mail `config --quiet` lulus; Caddy 2.11.7 `adapt --validate` lulus; PHP lint Roundcube lulus; `bash mail/tests/certificate-hook.sh` membuktikan instalasi awal, pergantian pasangan sertifikat, dan penolakan key tidak cocok tanpa mengganti sertifikat aktif. Pengujian hook memakai sertifikat lokal dan Docker stub, bukan issuance ACME atau restart DMS nyata. Gate MAIL-17/18/19 tetap terbuka sampai bukti produksi tersedia. Backup otomatis dan rate limit per akun belum diterapkan.

#### Pemeriksaan lokal lanjutan — 11 November 2026

- Roundcube image yang dipin mengonfirmasi pemanggilan refresh saat hook `refresh`, `keep-alive`, `storage_init` (sebelum akses IMAP), dan `smtp_connect`, serta hanya jika token kedaluwarsa. Tidak ada refresh periodik di latar.
- Keycloak discovery memasok `end_session_endpoint`, yang digunakan Roundcube untuk RP-Initiated Logout setelah task logout lokal. Penambahan discovery URL di konfigurasi Roundcube menutup prasyarat konfigurasi itu; klik logout belum berhasil diuji ulang.
- Pemeriksaan source menunjukkan refresh dengan respons HTTP 4xx memanggil `kill_session()`. Kegagalan request lain hanya mencatat error pada instance request; efek retry antar-request dan UX belum diuji runtime.
- `docker compose ... config --format json` diperiksa dengan assertion: DMS hanya pada network `mail`; Roundcube pada `mail` dan `proxy`; hanya SMTP TCP/25 dipublikasikan dan 587/993 sekadar internal. Lulus. Network `btek-mail-poc` lama masih ada tetapi 0 container terpasang; pemeriksaan runtime antar-container belum terulang.
- PHP lint `oauth.inc.php` lulus. Gate MAIL-12 tetap terbuka untuk matriks runtime di atas; gate lingkungan manual MAIL-31 (DNS/port/egress pada host Ubuntu) tetap terpisah.

## Pelaksanaan MAIL-12 dan MAIL-31 — 6 Desember 2026

- [x] Simpan PoC yang dapat dibuat ulang di [`mail/tests/acceptance.py`](../mail/tests/acceptance.py), memakai base Compose serta konfigurasi mail repository. Instruksi ada di [`mail/tests/README.md`](../mail/tests/README.md).
- [x] Jalankan suite dari keadaan kosong setelah menghapus hanya project/volume acceptance lama. Perintah: `python3 mail/tests/acceptance.py cleanup` lalu `python3 mail/tests/acceptance.py run` dari root repository WSL.
- [x] Semua **17 pemeriksaan lulus** pada 06-12-2026 21:43:13 UTC+07. `suite_complete=true` dan seluruh hasil `PASS` tercatat di `mail/runtime/acceptance/results.json` yang diabaikan Git. Container uji dihentikan setelah suite; state privat dipertahankan untuk diagnosis dan dapat dibuang memakai perintah `cleanup`.
- [x] Tambahkan prosedur pencabutan akses serta batasnya di [`mail/README.md`](../mail/README.md#revoking-mail-access).

### MAIL-12 — Bukti runtime SSO dan pencabutan akses

| Pemeriksaan | Hasil |
| --- | --- |
| Login dan inbox | Authorization Code + PKCE S256 melalui Roundcube, cookie HTTPS biasa, lalu inbox berhasil dibuka. |
| SMTP OAuth | Kirim langsung memakai XOAUTH2/STARTTLS dan kirim melalui form Roundcube; kedua pesan ditemukan kembali di IMAP. TLS CA dan hostname diverifikasi. |
| Refresh otomatis | Token PoC 45 detik; threshold Roundcube 35 detik, refresh pada request IMAP teramati 36 detik. Request kirim form Roundcube setelah threshold juga memperbarui token dan mengirim pesan. Tidak ada timer refresh latar. |
| Logout lokal/SSO | Logout tanpa CSRF menghasilkan 403 dan sesi tetap aktif. Logout dengan CSRF menghapus sesi Roundcube; `prompt=none` Keycloak sesudahnya menghasilkan `login_required`. |
| Pencabutan role | Refresh tetap 200, token baru kehilangan `mail_access=mail-user`, dan Dovecot menolak token itu. Roundcube memperbarui token namun sesi webnya dapat tetap ada; sesi web bukan bukti izin IMAP. |
| JWT lama dan sesi aktif | JWT yang sudah terbit masih diterima sebelum `exp`, lalu ditolak setelah `exp`. IMAP yang sudah terautentikasi tetap menerima NOOP sesudah expiry; `doveadm kick pilot@mail.test` terbukti memutus koneksi tersebut. |
| Disable user | JWT lama masih diterima sebelum expiry; refresh token ditolak 400 dan request refresh berikutnya mengakhiri sesi Roundcube. |
| Logout dari Keycloak | Admin logout user PoC menyebabkan refresh Roundcube berikutnya gagal dan sesi lokal berakhir. Tidak ada backchannel logout yang diasumsikan. |
| Keycloak mati/hidup | Saat container Keycloak dihentikan, JWT valid tetap diterima; refresh gagal, sesi Roundcube dipertahankan, JWT kedaluwarsa ditolak. Setelah Keycloak dihidupkan lagi, request berikutnya mencoba refresh ulang dan sesi berhasil pulih. |
| Cache dan batas pencabutan | `doveconf -h auth_cache_size` menghasilkan `0`; tidak ada auth cache aktif yang diandalkan. Batas terukur untuk autentikasi baru adalah expiry JWT uji, bukan perubahan role/logout. Pemutusan IMAP aktif memerlukan kick; token belum kedaluwarsa dapat dipakai menyambung kembali. |

Batas operasional IMAP: cabut role/disable user, logout sesi Keycloak, kick IMAP, tunggu seluruh token yang sudah terbit kedaluwarsa (termasuk toleransi jam), lalu kick dan periksa penolakan autentikasi lagi. Jika perlu menghentikan akses sebelum expiry, hentikan sementara `mailserver`, dengan dampak ke semua user. `doveadm kick` tidak memutus koneksi SMTP Postfix; masa hidup koneksi SMTP yang sudah terautentikasi belum diukur. Nilai 45 detik adalah konfigurasi uji, bukan nilai atau jaminan produksi. Lifetime token/sesi serta batas pencabutan produksi harus diverifikasi pada MAIL-34.

PoC menggunakan DMS 16.0.1/Dovecot 2.4.1-4, Roundcube 1.7.5-apache, Keycloak 26.8.1 (realm disposable `mail-poc`), Caddy 2.11.7, dan Docker Compose v5.1.3. Digest DMS/Roundcube sama dengan Compose repository; Keycloak dipin ke digest yang tercatat pada PoC 2 November. Secret dihasilkan acak pada setiap run, bukan credential produksi. Koreksi fixture yang diperlukan: public JWKS harus dapat dibaca proses Dovecot (direktori 755, public key 644), dan tambahan config Roundcube memakai satu direktori fixture agar tidak memasang file baru di dalam mount readonly.

### MAIL-31 — Validasi konfigurasi dan bukti network runtime

| Jenis bukti | Hasil |
| --- | --- |
| Validasi statis | Compose infra `config --quiet` lulus; render JSON Compose mail membuktikan DMS hanya di `mail`, Roundcube di `mail` dan `proxy`, serta hanya SMTP/25 dipublikasikan pada model produksi. Caddy produksi `adapt --validate` lulus dalam container tanpa network. |
| Isolasi resource uji | Project/network/volume memakai prefix `btek-mail-acceptance`; tidak memakai network `proxy`, volume produksi, atau container PoC November. Model uji hanya mempublikasikan `127.0.0.1:18443`, `:11993`, dan `:11587`; SMTP/25 produksi tidak di-bind. |
| Runtime | Membership network container diperiksa lewat Docker inspect: DMS hanya network mail uji, Roundcube mail+proxy uji. Caddy meneruskan ke alias `btek-mail-roundcube`. |
| Konektivitas internal | Roundcube membaca discovery HTTPS issuer termasuk `end_session_endpoint` dan terhubung ke DMS IMAPS; transaksi SMTP/STARTTLS dibuktikan oleh pesan yang diterima. Semua koneksi TLS uji memverifikasi CA/hostname. |
| Egress | Dari container DMS, DNS dan HTTPS ke discovery publik `https://sso.bteklabs.com/realms/btek/.well-known/openid-configuration` berhasil. Hanya GET read-only; tidak ada perubahan realm produksi. |

**Batas penerimaan:** MAIL-31 di Tahap 6 ditutup sesuai kriteria lingkungan terisolasi. Antrean B/C untuk host Ubuntu tujuan tetap belum selesai: listener/firewall TCP/25, outbound SMTP, DNS/PTR, `proxy` aktual, issuer dari host produksi, sertifikat publik, dan deployment/pilot belum dibuktikan oleh suite ini. MAIL-04, MAIL-18, MAIL-34, dan pekerjaan manual terkait tetap terbuka. Alur browser diuji melalui simulasi HTTP dengan TLS dan cookie Secure, bukan browser grafis atau hostname produksi. Tidak ada perubahan DNS, data mailbox nyata, realm Keycloak produksi, atau deployment produksi.

## Pelaksanaan MAIL-20 dan MAIL-24 — 6 Desember 2026

- [x] Tulis [`mail/scripts/provision-keycloak-client.py`](../mail/scripts/provision-keycloak-client.py) dan [`runbook Keycloak mail`](../mail/keycloak/README.md), tanpa dependency Python tambahan.
- [x] Tambahkan suite [`mail/tests/keycloak-provisioning.py`](../mail/tests/keycloak-provisioning.py) dengan Keycloak 26.8.1 disposable, FGAP v2, handler auth Docs asli, dan stack DMS/Roundcube yang dipin repository.
- [x] Jalankan suite dari fixture kosong: `python3 -B mail/tests/keycloak-provisioning.py cleanup` lalu `python3 -B mail/tests/keycloak-provisioning.py run` dari root WSL. **11 pemeriksaan lulus**, `suite_complete=true`, selesai 06-12-2026 22:11:17 UTC+07. Hasil tersanitasi dan fingerprint source ada di `mail/runtime/keycloak-provisioning/results.json` serta `source-hashes.json`, keduanya diabaikan Git.
- [x] Hentikan semua container fixture setelah suite; source btek-docs dibaca saja dan fingerprint script/template/`oidc.ts` tidak berubah.
- [ ] Operator menyiapkan stub/binding scope, principal FGAP, serta credential terbatas pada realm produksi, menjalankan provisioning, dan mengulang regresi kedua aplikasi pada deployment produksi. MAIL-20/24 utama tetap terbuka sesuai aturan bahwa kode selesai belum berarti tindakan produksi selesai.

### MAIL-20 — Perilaku provisioning dan pembatasan hak

| Pemeriksaan | Bukti |
| --- | --- |
| Target dan preservasi | Pembuatan client mail pertama berhasil; snapshot realm, client Docs, dan daftar user tetap identik. Tidak ada endpoint create/import/update realm atau pengelolaan user di CLI. |
| Credential terbatas | Operator fixture hanya memiliki `query-clients` dan FGAP Clients `view`, `manage`, `map-roles-client-scope` untuk UUID `btek-roundcube`; tanpa `view-clients`/`manage-clients`/`manage-users`/`realm-admin`. |
| Penolakan server | Token terdelegasi mendapat 403 untuk update realm, update client Docs, disable user, serta GET secret client Docs. Pembatasan diuji terhadap Keycloak nyata. |
| Role dan scope khusus | Role `mail-user` sengaja dihapus pada fixture; principal terdelegasi berhasil membuatnya kembali dan menautkan role scope. Mapper mail diletakkan pada dedicated client scope; scope realm bersama tidak diubah. |
| Idempotensi | Dua rerun terdelegasi mempertahankan secret, UUID client dan mapper, realm, serta client Docs. File initial secret sengaja diganti nilainya; secret server tetap sama. |
| Kompatibilitas runtime | Roundcube berhasil login SSO, membuka inbox, memperbarui token saat kirim, dan mengirim pesan SMTP OAuth yang diterima kembali lewat IMAP TLS. Tidak ada verifikasi TLS yang dimatikan. |

**Batas Keycloak 26.8.1 yang dibuktikan:** FGAP client-specific tidak mengizinkan pengelolaan binding shared client scopes; metadata scope juga disaring untuk operator terbatas. PUT `defaultClientScopes`/`optionalClientScopes` pada representasi client tidak merekonsiliasi binding yang sudah ada; endpoint binding terpisah menolak PUT/DELETE dengan 403 pada principal terbatas. Karena itu operator menyiapkan hanya shared `email`/`profile` sebagai default dan tanpa optional scope pada stub sebelum delegasi. CLI mengelola mapper pada dedicated scope dan role scope client; tidak menaikkan principal menjadi pengelola seluruh client. Initial creation mendapat binding tersebut saat pembuatan dan diuji memakai admin fixture, sedangkan role repair/rerun diuji memakai principal terbatas. Token/operator credential tidak masuk environment Roundcube. Rerun terhadap client yang sudah ada tidak mengirim atau meregenerasi secret.

### MAIL-24 — Regresi provisioning dan login Docs

Urutan yang lulus: provisioning Docs → login melalui handler Docs → initial provisioning mail → role repair/rerun mail terdelegasi → **(provisioning Docs → provisioning mail terdelegasi → login Docs) × 2** → login/kirim Roundcube → login Docs lagi. Setelah setiap provisioning Docs, client mail tetap identik; setelah provisioning mail, client Docs tetap identik. Callback aplikasi menggunakan source `beginLogin`, `finishLogin`, dan `getSession` asli, menjalankan verifikasi nonce/state/PKCE, role `btek-docs-user`, dan pembuatan/pembacaan cookie `btek_session` bertanda Secure.

Source provisioning Docs yang dipakai berasal dari checkout sibling `btek-docs/btek-docs-app`. Hanya literal lokasi `infra_dir=/opt/infra` diganti ke direktori fixture dalam salinan privat; seluruh statement provisioning lainnya dan template realm tetap sama. Wrapper discovery container dibatasi pada dua container fixture; rendering Bun serta mutasi `kcadm.sh` dijalankan sungguhan dari WSL. Container auth hanya memasang source auth, adapter uji, dan CA publik; tidak memasang socket Docker host.

Field realm global yang masih ditulis provisioning Docs: `realm=btek`, `enabled=true`, `registrationAllowed=false`, `loginWithEmailAllowed=true`, `resetPasswordAllowed=false`. Mail tidak menulis kelima field itu, `verifyEmail`, atau authentication flow. Docs juga memperbarui secret client miliknya dari `OIDC_CLIENT_SECRET`; kesesuaian dengan runtime Docs tetap tanggung jawab deployment Docs. Konfigurasi mail tidak dimasukkan ke template realm milik Docs.

**Batas penerimaan:** suite ini memakai HTTPS/CA lokal dengan verifikasi peer/hostname, client/akun buatan, project `btek-mail-keycloak-test`, dan direktori runtime privat. Adapter menguji handler auth nyata, bukan keseluruhan frontend/database Docs atau browser grafis. Tidak ada deployment, realm/user/mailbox, credential, atau DNS produksi yang diubah. Aktivasi/principal produksi dan uji penerimaan host produksi tetap antrean B/C dan MAIL-34; gate MAIL-20/24 tidak dianggap selesai produksi oleh hasil lokal ini.

## Pelaksanaan MAIL-21–23 — 7 Desember 2026

- [x] Tambahkan [panduan praktis bahasa Indonesia membuat email baru](../mail/CREATE-MAILBOX.md): konteks server `/opt/infra/mail`/project btek-mail, pemeriksaan benturan identitas, user Keycloak, mailbox interaktif tanpa password di argumen, kuota 1 GiB, client role paling akhir, fresh login/kirim-terima/refresh serta penanganan kegagalan tanpa menghapus data. Tautkan dari README dan runbook lifecycle. Perubahan ini hanya dokumentasi; tidak membuat user/mailbox produksi atau menutup gate penerimaan MAIL-21.

- [x] Dokumentasikan perintah onboarding, kuota/alias, pemisahan role/identitas, offboarding, perubahan kanonis, validasi dan rollback dalam [`mail/MAILBOX-OPERATIONS.md`](../mail/MAILBOX-OPERATIONS.md).
- [x] Catat keputusan pengguna: **retensi/arsip/hapus/forward belum ditetapkan; wajib keputusan operator**. Form keputusan mempunyai gate UNSET; tidak ada hapus/forward/arsip otomatis. Retensi snapshot backup dua tahun tidak dijadikan retensi mailbox. Akses akun yang sudah ada dapat dicabut tanpa memutuskan disposition, dengan data/routing dipertahankan.
- [x] Tambahkan [`rehearsal lifecycle`](../mail/tests/mailbox-lifecycle.py), jalankan dari fixture kosong menggunakan `python3 -B mail/tests/mailbox-lifecycle.py cleanup` lalu `python3 -B mail/tests/mailbox-lifecycle.py run`. **8 pemeriksaan lulus**, `suite_complete=true`, selesai 07-12-2026 06:16:29 UTC+07. Bukti tersanitasi ada di `mail/runtime/mailbox-lifecycle/results.json`, diabaikan Git.
- [x] Koreksi dokumentasi kuota: image yang dipin tidak menyediakan `setup quota get`; gunakan `doveadm quota get -u ADDRESS` dan tunggu propagasi changedetector.
- [x] Hentikan seluruh container fixture setelah pengujian. Tidak ada konfigurasi Postfix/Dovecot produksi baru atau perubahan pada hook DMS yang diperlukan; prosedur memakai CLI/setup native.
- [ ] Isi kebijakan disposition/retensi, verifikasi backup/restore dan identity policy, lalu jalankan/terima pilot produksi. Item MAIL-21–23 utama tetap terbuka untuk sisi manual produksi sesuai aturan checklist; bagian artefak/runbook dan rehearsal lokal sudah ditutup.

### MAIL-21 — Onboarding dan kuota

Pada DMS 16.0.1/Dovecot 2.4.1-4, user PoC tanpa role mail ditolak oleh IMAP OAuth. Mailbox dan kuota dipastikan tersedia terlebih dahulu, lalu role diberikan dan akses inbox/kirim lokal berhasil. `setup quota set ADDRESS 1G` tidak langsung menjamin hasil runtime; rehearsal menunggu `doveadm quota get` menunjukkan STORAGE limit 1048576 KiB. Runbook mewajibkan email unik/terverifikasi dan admin-only editing, cocok dengan daftar akun FILE asli (bukan synthetic alias userdb), serta role client `btek-roundcube/mail-user` paling akhir. Token provisioning MAIL-20 bukan token pengelolaan user.

### MAIL-22 — Offboarding tanpa disposition otomatis

Rehearsal menghapus role mail, logout sesi Keycloak, menunggu JWT yang sudah terbit kedaluwarsa, mengakhiri koneksi melalui kick/recreate, lalu membuktikan JWT lama dan token baru tanpa role ditolak. Pesan awal tetap ditemukan di mailbox. Tidak ada mailbox nyata, penghapusan isi mail, atau forward eksternal. Runbook membedakan mail-only removal dari disable seluruh identitas (yang memengaruhi Docs), serta IMAP kick dari pemutusan sesi SMTP. Incoming mail tidak otomatis berhenti oleh pencabutan SSO. Routing/retensi/forward/arsip/hapus akun nyata tetap memerlukan keputusan tercatat.

### MAIL-23 — Alias dan perubahan kanonis

| Pemeriksaan | Hasil |
| --- | --- |
| Alias penerimaan | `setup alias add` dan `postmap -q` menunjuk akun kanonis; pesan ke alias ditemukan di mailbox tersebut. |
| Izin sender bawaan | Dengan SPOOF_PROTECTION=1, recipient alias juga dapat memakai alias sebagai envelope sender melalui sender-login maps. Receiving alias bukan otomatis receive-only. |
| Identitas alias | Token OAuth dengan email alias berhasil membuka mailbox target melalui quota synthetic userdb. Karena itu alias tidak boleh menjadi email kanonis identitas SSO lain; runbook mengharuskan inventaris akun/alias/reserved address, uniqueness dan admin-only email editing sebelum grant/reaktivasi. |
| Receive-only | `setup email restrict add send ALIAS` diikuti **recreate** native DMS membuat submission envelope alias ditolak; canonical sender dan delivery alias tetap berhasil. |
| Alamat kanonis baru | Buat target kosong/kuota, tahan akses dan SMTP, jalankan `doveadm backup` satu arah, verifikasi pesan, pertahankan file lama dengan account removal `-n`, pulihkan alias yang disetujui ke target baru dan ubah email pada UUID SSO yang sama. Login alamat baru dan delivery nama lama ke target baru berhasil; token baru tidak dapat dipakai mengautentikasi nama lama. |

**Temuan penerapan restriction:** pada image yang dipin, CLI live menambahkan check ke global `smtpd_sender_restrictions`, sedangkan submission memakai `mua_sender_restrictions`. Log restart menyatakan sebagian besar setup dilewati; restart container yang sama belum memasang deny pada jalur submission. `up -d --force-recreate --no-deps mailserver` dengan config/volume yang sama menjalankan ulang setup native, memasang check pada chain yang dipakai submission, dan lulus uji negatif. Runbook mengharuskan recreate terjadwal serta verifikasi konfigurasi dan koneksi baru; tidak memakai `down -v` atau menonaktifkan anti-spoofing. Pemeriksaan sender ini untuk MAIL FROM, bukan bukti enforcement header From.

**Batas migrasi:** `doveadm backup` dapat menghapus mail yang hanya ada di target, sehingga target harus baru/kosong dan tidak menerima perubahan sampai cutover. `setup email del -n` mempertahankan file mail tetapi menghapus akun, alias terkait dan kuota; hanya dilakukan pada fixture dengan keputusan keep-data/local-alias simulasi. Ini bukan persetujuan kebijakan organisasi. Kontak/preferences Roundcube SQLite, Sieve/home, arsip, backup off-host, pemulihan produksi dan browser grafis tidak divalidasi oleh rehearsal ini. Gate produksi B/C tetap terbuka; tidak ada akun, realm, data mailbox, DNS, atau routing produksi yang diubah.

## Pelaksanaan MAIL-17–19 — 7 Desember 2026

- [x] Catat konfirmasi pengguna: limit wajib **maksimal 100 submission/akun dalam jendela berjalan 60 menit**. Token bucket rata-rata/burst bukan implementasi kebijakan ini.
- [x] Lengkapi [`Compose mail`](../mail/compose.yaml), limiter Lua Rspamd/Redis di `mail/config/rspamd/`, milter fail-closed, healthcheck fungsional, log rotation, dan runbook ingress/TLS/policy di [`mail/README.md`](../mail/README.md).
- [x] Perkuat [`hook sertifikat`](../mail/scripts/install-certificate.sh): trusted chain, hostname, minimal 24 jam sisa validity, key match, lock dan atomic pointer.
- [x] `bash mail/tests/certificate-hook.sh` lulus: instalasi/renewal, concurrent first installs, hostname salah, chain tidak dipercaya, sisa validity kurang dari 24 jam dan key mismatch; input invalid tidak mengubah active pointer.
- [x] Jalankan [`suite policy`](../mail/tests/mail-policy.py) dari fixture kosong: `python3 -B mail/tests/mail-policy.py cleanup` lalu `python3 -B mail/tests/mail-policy.py run`. **17 pemeriksaan utama lulus**, kemudian **2 probe terarah tambahan** untuk sender yang tidak dimiliki dan sertifikat SMTP/IMAPS juga lulus; total **19 hasil PASS**, selesai 07-12-2026 06:45:25 UTC+07. Hasil dan metadata kedua jenis run ada di `mail/runtime/mail-policy/results.json`, diabaikan Git.
- [x] Hentikan seluruh container fixture. Tidak ada DNS, credential/provider ACME, Caddy reload produksi, realm/mailbox produksi, atau penerima eksternal yang diubah/digunakan.
- [ ] Operator menjalankan preflight host, menyiapkan DNS/credential, menerbitkan sertifikat publik dan timer renewal, memverifikasi peak resource/monitoring, lalu menerapkan backend dahulu dan ingress setelah pilot lulus. Gate MAIL-17/18/19 utama tetap terbuka untuk produksi.

### MAIL-17 — Ingress dan urutan aktivasi

Compose infra/mail serta Caddy produksi tervalidasi; `WEBMAIL_PUBLIC_URL` tetap dirender/persist pada workflow infra. Fixture memakai site webmail asli dari Caddyfile, dengan hanya TLS CA lokal dan callback probe sebagai adaptasi uji. Roundcube dapat login lewat HTTPS dengan alias `btek-mail-roundcube`; backend tidak mempublikasikan HTTP webmail ke host. Runbook mensyaratkan backend/cert/JWKS/health/pilot siap sebelum validate/reload Caddy. Tidak ada deploy atau perubahan endpoint publik dari pekerjaan kode ini.

### MAIL-18 — Renewal yang dibuktikan pada service nyata

Hook memvalidasi certificate chain terhadap trust store OpenSSL, hostname (default `mail.bteklabs.com`, argumen ketiga untuk host lain), sisa validity minimal 24 jam, serta pubkey/private-key match. `flock` menserialisasi install; `current` berpindah atomik ke release berisi pasangan lengkap. Key dipasang mode 600, release lama dipertahankan untuk rollback terkontrol. Ketika service berjalan, hanya `mailserver` pada project yang dipilih Compose yang direstart.

Pada fixture, pasangan baru ditandatangani CA lokal tepercaya. Hook dijalankan sungguhan dengan `COMPOSE_PROJECT_NAME` fixture, bukan Docker stub; IMAPS kemudian menyajikan fingerprint baru. Probe tambahan membuktikan SMTP STARTTLS dan IMAPS menyajikan fingerprint cert baru yang sama dengan verifikasi CA/hostname tetap aktif. Unit shell juga memeriksa concurrent install dan penolakan input invalid. Ini **bukan** bukti issuance DNS-01, timer Certbot, trust CA publik atau routing SMTP produksi. Restart tetap memutus sesi mail; kegagalan restart harus ditangani operator, bukan dianggap renewal selesai.

### MAIL-19 — Enforcement dan batas operasi

| Pemeriksaan | Bukti |
| --- | --- |
| Strict rolling window | Operasi Redis Lua menghapus event berusia minimal 60 menit, memeriksa kapasitas dan menambah satu event secara atomik. Dari 110 request concurrent, tepat 100 masuk dan 10 ditolak; satu slot tersedia hanya setelah event lama diekspirasi. |
| SMTP nyata | OAuth submission pertama sampai ke-100 diterima; ke-101 mendapat penundaan 4xx. Redis key mengikuti SASL account lower-case, bukan envelope sender atau jumlah recipient. |
| Preservasi dan outage | Counter 100 tetap ada setelah recreate DMS. Redis mati menyebabkan temporary failure; Rspamd mati juga tidak membuka bypass (Postfix mengembalikan 4xx, dapat terjadi sebelum DATA). |
| Persistensi | Redis loopback dengan AOF dan appendfsync always; state berada pada volume mail-state. Kehilangan/rollback state menghilangkan history: submission harus ditahan satu jendela penuh sejak admission terakhir yang mungkin bila history tidak diketahui. |
| Ukuran/kuota/spam | Pesan lebih dari 25 MiB ditolak SMTP 552; quota fixture kecil menolak IMAP APPEND dengan OVERQUOTA lalu dikembalikan ke 1 GiB. GTUBE ditolak oleh Rspamd pada authenticated submission. |
| Anti-spoofing | Probe OAuth terautentikasi sebagai pilot menolak envelope sender milik alamat lain dengan SMTP 553. Ini tidak membuktikan enforcement header From; aturan alias tetap mengikuti runbook lifecycle. |
| Health/isolation | Native required services, Redis PING, controller HTTP ping dan listener SMTP/IMAPS diperiksa. Controller hanya loopback dan tidak dapat diakses Roundcube melalui mail network; privileged File/Path/Shm inputs dimatikan. |
| Resource/log | Docker inspect membuktikan DMS 1 CPU/1 GiB dan log json-file 10m × 3. Config logrotate mail/Rspamd adalah daily/rotate 7. Roundcube tetap pada limit sebelumnya. |

Limiter adalah postfilter khusus, bukan token-bucket Rspamd. Scan yang sudah reject/soft-reject tidak diadmit; admission yang kemudian gagal di MTA/koneksi dapat tetap dihitung, sehingga batas bersifat konservatif dan bukan jumlah mail yang pasti delivered. Unauthenticated inbound tidak menggunakan limit akun ini. Postfix milter_default_action=tempfail berarti gangguan Rspamd dapat menunda inbound juga; tidak ada queue/resend otomatis baru di Roundcube. Jangan menghapus Redis DB/counter produksi untuk melewati limit.

ClamAV tetap nonaktif sesuai profil awal; antispam bukan jaminan antivirus. Alert disk 80%/90%, queue/backup/certificate monitoring, pengukuran peak host 2-core/4-GB, PTR/firewall/SMTP egress, sertifikat publik, delivery eksternal dan acceptance produksi tetap gate MAIL-03/04/18/26/32/34. Fixture memakai CA/account lokal, DMS 16.0.1 (Rspamd 4.1.5), dan token uji 600 detik agar saturation test selesai; lifetime token produksi tidak diubah. Counter/dokumen/state riil organisasi tidak digunakan.

## Pelaksanaan MAIL-26–28 — 7 Desember 2026

- [x] Tambahkan [`runbook operasi backup/monitoring`](../mail/BACKUP-OPERATIONS.md), [`config contoh`](../mail/operations.example.json), helper Restic pinned, probe read-only, template timer systemd dan rules Prometheus. Tidak ada timer produksi yang dipasang.
- [x] Rekam tujuan `sftp:libra@202.83.121.172:/home/libra/backups` dan klarifikasi `/home/libra/.ssh/` berada di server backup. Kredensial klien mail host, pemegang/lokasi salinan password pemulihan, RTO serta pemilik/rute penerima alert tetap mandatory sebelum aktivasi; tidak menebak private key dari direktori remote.
- [x] Siapkan helper alias postmaster/abuse ke mailbox kanonis yang dipilih operator, tolak konflik target, dan terapkan receive-only melalui native send deny + recreate DMS. Rehearsal membuktikan alias resolve, null envelope diterima pada SMTP lokal, pesan sampai, dan RCPT tidak dikenal ditolak 550 sebelum DATA.
- [x] Snapshot terenkripsi membaca mount aktual setelah Roundcube/DMS berhenti, mencakup data/state/log/SQLite, bind config, nested overrides dan recovery secrets yang diperlukan. Helper tidak memasang socket Docker. Up/resume hanya layanan yang tadinya berjalan; kegagalan mempertahankan snapshot sukses sebelumnya. Lock TLS berbagi dengan hook instalasi; writer konfigurasi/admin lain wajib dijadwalkan di luar window.
- [x] Terapkan interval 14 hari dari snapshot sukses, hourly catch-up, serta expiry dua tahun kalender dari **masing-masing** snapshot. Uji leap day, penghapusan snapshot lama milik project sendiri, preservasi snapshot baru/project lain, pending backup tidak tersedia untuk restore, serta penolakan timestamp masa depan.
- [x] Restore memakai ID lengkap, manifest dan `--verify`, empat volume baru, network internal dan tanpa port/start otomatis. Tolak target yang sudah ada serta layout volume sumber tidak sesuai. Fixture ingress/SSO hanya dihubungkan secara eksplisit untuk pemeriksaan fungsional lokal.
- [x] [`Rehearsal`](../mail/tests/backup-restore.py): ulang dari fixture kosong, lalu probe `safety` terarah untuk lock TLS, preservasi layanan yang berhenti, layout volume dan kegagalan retention. **14 pemeriksaan task PASS**, selesai **07-12-2026 07:29:53 UTC+07**. Bukti privat/redacted: `mail/runtime/backup-restore/backup-results.json`; baseline monitor: `monitor-baseline.json`. Syntax Python dan `git diff --check` lulus.
- [x] Buktikan pemulihan pesan mailbox, alias, kontak/preferensi SQLite, fingerprint DKIM/TLS/JWKS, Redis AOF/state dan fresh SSO web login. Waktu restore file **1,34 detik**, hingga pemeriksaan fungsional lulus **32,29 detik**, di bawah **RTO fixture 300 detik**. Angka ini hanya data sintetis kecil pada Docker lokal, bukan RTO produksi atau bukti pemulihan seluruh Keycloak/host.
- [x] Uji password salah ditolak, backup failure tetap resume, baseline monitor tanpa critical, disk critical, backup stale, discovery SSO tidak tersedia, certificate warning dan retention failure terdeteksi. Hentikan seluruh container fixture; data privat tetap tersedia sampai cleanup terarah.
- [ ] Lengkapi kredensial/escrow/RTO/alert; uji SFTP nyata, kapasitas dan restore dari luar host; pulihkan Keycloak sesuai prosedur infra; uji rute alert/acknowledgement, DSN eksternal dan dampak downtime produksi; terima RTO pada dataset nyata sebelum memasang timer dan menerima MAIL-26–28 utama. Tidak ada koneksi/perubahan server backup, mailbox/realm produksi, DNS, atau pengiriman eksternal dalam task ini.

## Pelaksanaan MAIL-29–30 — 7 Desember 2026

### MAIL-29 — Workflow dan validasi deploy

- [x] Tambahkan [workflow mail](../.github/workflows/deploy-mail.yml) dengan trigger manual/tag `mail-v*`, permissions contents read, environment `mail-production`, namespace input/secret `MAIL_*`, concurrency `production-mail` dan cancel-in-progress false. Tidak memakai credential bootstrap infra.
- [x] Tambahkan [transport CI](../mail/scripts/deploy-mail-ci.sh): validasi path/host/port sebelum SSH, verified known_hosts/StrictHostKeyChecking/BatchMode, bundle privat allowlist, quiet Compose render dan cleanup lokal. Tidak mengirim runtime atau `.env` developer; candidate env dibuat dari input environment dan tidak dicetak/diunggah sebagai artifact.
- [x] Tambahkan [helper host](../mail/scripts/deploy-mail.py): preflight Compose/image digest/file/secret, local Docker/proxy, konsistensi issuer, akun pilot, RS256 public keys/readability serta trust/hostname/expiry/key TLS. Tolak perubahan volume/path runtime/DES key existing dan symlink tujuan kode.
- [x] Gunakan lock operations yang sama dengan backup/retention/restore dan lock instalasi TLS. Simpan checkpoint kode/env privat sebelum mengganti kode; prune hanya file statis usang, pertahankan akun/alias/DKIM runtime dan empat volume. Recreate kedua service memakai `--force-recreate --no-deps --wait`; periksa native DMS, health kedua container serta SQLite quick_check/tabel inti. Tidak ada down-v, reset akun, atau automatic downgrade schema.
- [x] Verifikasi workflow infra yang sudah ada mempertahankan `WEBMAIL_PUBLIC_URL` saat merender env; dokumentasikan variable tersebut pada README. Workflow mail tidak menjalankan stack infra atau reload Caddy. Aktivasi route tetap tahap setelah pilot backend.
- [x] [Suite deploy](../mail/tests/deployment.py) **17/17 lulus**, selesai **07-12-2026 07:55:31 UTC+07**. Bukti redacted `mail/runtime/deployment/results.json`. Compose/OpenSSL dan operasi file/checkpoint/rollback diuji nyata; Docker one-off tanpa jaringan/port/mount menguji fidelity dotenv, serta SQLite pada image Roundcube nyata menguji tabel lengkap/tidak lengkap. SSH/SCP, deploy/inspect backend, pull/recreate/health responses menggunakan simulasi. Uji juga kegagalan transport, path shell berbahaya, permission, issuer/TLS mismatch/untrusted, runtime/key drift, locks dan checkpoint pada kegagalan.
- [x] `bash -n mail/scripts/deploy-mail-ci.sh`, syntax Python dan `git diff --check` lulus. Tidak ada container uji yang masih berjalan. Tidak ada deploy SSH, GitHub Environment/secret change, reload Caddy, DNS, account/realm produksi atau pengiriman eksternal.
- [ ] Operator mengisi environment GitHub/credential, menyiapkan host/runtime/operations config dan backup/restore teruji, lalu menjalankan workflow serta menerima TLS served, fresh SSO/refresh/inbox/send/receive/alias/kuota, queue dan regresi btek-docs produksi. MAIL-29 utama dan antrean B tetap terbuka untuk bagian ini.

### MAIL-30 — Upgrade, rollback dan rotasi

- [x] Tulis [runbook deploy dan operasi](../mail/DEPLOY-OPERATIONS.md) untuk input/bootstrap, upgrade digest dan review breaking changes DMS/Dovecot/Roundcube, migrasi schema/UID/GID/OAuth/JWKS/Redis, maintenance window dan pemeriksaan harian.
- [x] Dokumentasikan dan uji alur checkpoint rollback kode/env yang schema-compatible; jika tidak kompatibel, arahkan restore pre-upgrade ke project/volume baru dan rekonsiliasi pesan. Checkpoint tidak diklaim sebagai backup mailbox/SQLite. Catat bahwa startup image Roundcube yang dipin dapat melanjutkan setelah initdb/update gagal; TCP/health saja bukan bukti keberhasilan migrasi.
- [x] Dokumentasikan rotasi hanya client `btek-roundcube`, conditional overlap policy yang harus diuji dan dibatasi client mail, update secret GitHub, fresh login/refresh, invalidasi secret lama, serta roll-forward jika secret lama sudah dicabut. Tidak mengubah policy realm global atau client btek-docs otomatis.
- [x] Dokumentasikan maintenance terpisah DES/session key, escrow key lama untuk backup, preservasi kontak/preferences, renewal TLS dengan hook yang sudah ada, overlap JWKS sesuai lifetime token, revocation/kick/hold, serta rotasi identitas SSH/backup. Tidak ada rotasi credential asli atau upgrade image produksi dalam task dokumentasi ini.

## Pelaksanaan MAIL-03 dan MAIL-05 — 7 Desember 2026

### MAIL-03 — Lembar peak dan kapasitas host

- [x] Tambahkan [lembar host readiness](../mail/HOST-READINESS.md) dengan identitas bukti, perbedaan CPU/RAM provider vs OS/cgroup, baseline sesudah tuning, window pilot/peak, command sampling read-only CPU/RAM/PSI/swap/I/O/disk/inode/container serta delta restart/OOM/health/queue.
- [x] Tetapkan field UNSET untuk data yang belum ada, interval/jumlah sampel, konkuren dan latency. IOPS yang tidak terukur bukan nol; vmstat/iostat sampel pertama sejak boot tidak dijadikan peak window. Output queue/journal disimpan privat, hanya ringkasannya masuk lembar.
- [x] Tambahkan perhitungan headroom sampai disk warning/critical 80%/90%, pertumbuhan mailbox, batas kuota vs proyeksi, filesystem aktual vs ukuran disk virtual, kapasitas backup fisik dua tahun dan margin/prune. Jadwal/retensi serta profil kuota/size/rate/antivirus tetap keputusan yang sudah ada, tidak diubah.
- [x] Review read-only batas file Compose infra/mail dan `../btek-docs/btek-docs-app/compose.production.yaml`: total plafon RAM **6,5625 GiB** sebelum OS; CPU caps infra+mail **2,95 CPU**, aplikasi belum diberi CPU caps. Ini bukan pemakaian aktual; risiko peak terhadap spesifikasi 2-core/4-GB perlu diterima dengan data host atau tambah/pisahkan kapasitas. Limit produksi tidak disentuh.
- [ ] Operator menjalankan window representatif pada host produksi, menjelaskan perbedaan logical CPU/RAM OS/provider, mengisi peak/growth/backup/RTO/alert dan menandatangani GO/HOLD. Snapshot idle November tetap bukti historis saja. Tidak memakai WSL lokal untuk menggantikan bukti produksi; akses SSH sebelumnya ditolak dan tidak ada credential baru yang diberikan.

### MAIL-05 — Discovery publik dan daftar audit realm

- [x] Tambahkan [lembar realm readiness](../mail/keycloak/READINESS.md) untuk versi actual, realm global, User Profile/federation, kepemilikan/keunikan/admin-edit email, status verified user pilot, role/claim/client mail, MFA browser/client override/enrollment/recovery, token/session/revocation, least privilege provisioning serta regresi btek-docs. NOT_VISIBLE/NOT_CHECKED tidak dianggap lulus.
- [x] Ulang GET discovery `https://sso.bteklabs.com/realms/btek/.well-known/openid-configuration` dengan client Python system-CA, tanpa proxy/redirect/token/Admin API pada **07-12-2026 07:59:45 UTC+07**: HTTP 200, issuer tepat, scope openid/email/profile, Authorization Code/code response, PKCE S256, client-secret basic/post serta lima endpoint OIDC HTTPS di origin/realm yang sesuai lulus. Simpan hanya hasil boolean/status publik di [discovery-readiness.json](../mail/keycloak/discovery-readiness.json); tidak menyimpan token, user atau credential.
- [x] Jelaskan bahwa discovery bukan bukti konfigurasi client/MFA/verified-email atau login produksi. Dovecot memeriksa mail_access, sehingga gate verified-email/identity dan role assignment harus diperiksa operator/IdP; claim yang dipancarkan saja tidak menegakkan policy. Audit ini tidak menjalankan provisioner, mengubah realm global, membaca secret client, atau melakukan percobaan write pada client produksi lain.
- [ ] Admin/auditor yang berizin mengisi actual realm/user/email/MFA/effective permissions dan bukti pilot/refresh/revocation/regresi produksi; policy yang belum dipilih wajib diputuskan owner. Tanpa bukti ini MAIL-05 utama tetap terbuka.

Validasi artefak: seluruh tautan lokal pada dua lembar dan README terkait ter-resolve, **10 blok shell lolos `bash -n`** tanpa mengeksekusi sampling host, JSON bukti konsisten, dan `git diff --check` lulus. Tidak ada benchmark/load test, paket baru, deploy, akun/secret produksi, perubahan resource limit, MFA atau policy realm dalam pekerjaan ini.

## Konfirmasi operator — deployment produksi tersedia

Pengguna mengonfirmasi pada 7 Desember 2026 bahwa email telah dideploy di server
target dan dapat digunakan melalui `https://webmail.bteklabs.com`; lima baris
antrean B yang dipilih pengguna ditandai selesai berdasarkan konfirmasi tersebut.
Catatan lama tentang belum adanya deployment adalah status historis. Tidak ada
command/output server, angka peak atau bukti renewal baru yang dilampirkan pada
konfirmasi ini, dan agen tidak melakukan pemeriksaan/deploy independen.

Tindak lanjut berikutnya tetap terpisah dari sekadar webmail dapat digunakan:

- [ ] **MAIL-19 produksi:** Catat native health, Redis/Rspamd, effective Postfix size/anti-spoof/milter policy, kuota, limiter rolling-window/persistensi, log rotation serta limit aktual. Gunakan akun pilot dan lab untuk uji batas/outage; jangan membanjiri atau mematikan dependency produksi untuk mengulang suite lokal.
- [ ] **MAIL-26 produksi:** Tetapkan mailbox operasional dan owner/receiver alert, verifikasi postmaster/abuse dan bounce, isi operations config privat, jalankan probe manual dan tinjau hasilnya. Hubungkan collector/rules/receiver, aktifkan timer monitor setelah rute siap, lalu uji alert sampai diterima/diakui. Status backup/retention yang belum siap tetap dicatat sebagai dependency MAIL-27–28, bukan dianggap sehat.

MAIL-19/26 utama belum ditutup hanya berdasarkan keberhasilan login/penggunaan
webmail. Tidak ada perubahan policy atau instalasi timer produksi pada pembaruan ini.

## Bukti runtime MAIL-19/26 dari operator — 7 Desember 2026

Sumber: output command pada host target `taurus` yang dikirim pengguna; monitor
sampled_at **2026-12-07 05:48:54 UTC / 12:48:54 UTC+07**. Agen tidak menjalankan
command pada host produksi atau membaca operations config privat.

### MAIL-19 — Pemeriksaan yang sudah terbukti

- [x] DMS dan Roundcube dilaporkan healthy setelah sekitar 53 menit, dengan digest
  sesuai Compose repository. Hanya SMTP dipublikasikan pada `202.83.121.173:25`;
  port lain pada output adalah port container, bukan bukti publikasi host.
- [x] Native hook dijalankan tanpa output/error yang dilaporkan; Redis PONG,
  Rspamd configtest syntax OK. Monitor membaca controller Rspamd dan mencatat
  scanned=2, rejected=0, deferred=0 pada sampel ini.
- [x] Effective Postfix `message_size_limit=26214400`, `milter_default_action=tempfail`,
  serta `reject_authenticated_sender_login_mismatch` pada mua_sender_restrictions.
- [x] Quota command akun pilot mengembalikan STORAGE value=156, limit=1098752,
  message count=1. Kuota aktif, tetapi kesesuaian limit persis 1 GiB belum ditutup.
- [x] Cocokkan effective `quota_storage_size`: operator mengonfirmasi **1073M**,
  `mailbox_size_limit=1073741824` dan `virtual_mailbox_limit=1073741824`. Inspeksi read-only
  image DMS pinned menunjukkan `POSTFIX_MAILBOX_SIZE_LIMIT / 1000000` kemudian
  suffix M pada `setup.d/dovecot.sh:181–189`; nilai input 1073741824 menghasilkan
  1073M, konsisten dengan limit STORAGE 1098752, sedikit di atas 1 GiB. Jangan
  mengganti input Postfix atau kuota akun tanpa memastikan konfigurasi actual.
- [ ] Bukti enforcement strict rolling 100/60 menit, persistensi/fail-closed, spam/
  sender rejection, log rotation dan resource limit actual masih diperlukan untuk
  penutupan MAIL-19; setting yang terbaca bukan bukti seluruh enforcement.

### MAIL-26 — Hasil monitor dan tindak lanjut

- [x] Monitor berjalan dan melaporkan service_up=1 untuk kedua service; queue=0,
  oldest=0, SSO discovery up=1, sertifikat tersisa sekitar 89,9 hari dan disk
  docker_data/runtime 31,22%. Zero auth/reject log lines berlaku hanya pada window
  probe, bukan bukti tidak pernah ada kegagalan.
- [x] Lima critical teridentifikasi: service_addresses probe failed,
  no_successful_backup, alert_owner kosong, alert_receiver kosong, dan retention
  failed/missing/stale (age=-1). Warning=0. Tidak menganggap critical tersebut sehat.
- [x] Preview service-addresses pada host sekarang lulus dengan
  `service_aliases_to_add=[]`, `applied=false`, `sender_policy=receive_only`.
  Target kanonis dan alias penerimaan diterima helper; tidak perlu apply untuk
  menambahkan alias. Label sender_policy pada preview bukan bukti sender deny
  sudah aktif atau uji delivery; rerun monitor dan uji sender/delivery tetap diperlukan.
- [ ] Tetapkan owner dan receiver alert nyata. Periksa status backup/retention pada
  state_directory yang sama dengan job; age=-1 berarti monitor tidak menemukan
  bukti sukses, bukan bukti pasti semua repository kosong. Selesaikan MAIL-27–28
  dan jalankan ulang probe; jangan memalsukan status atau menonaktifkan alarm.
- [ ] Setelah alias diverifikasi/diterapkan pada window yang sesuai, uji delivery
  postmaster/abuse, receiver/acknowledgement serta jalur collector/rules/timer.

Checklist diperbarui berdasarkan bukti operator; MAIL-19/26 belum ditutup penuh.
Tidak ada restart, perubahan kuota, alias, secret, backup atau timer produksi
yang dilakukan agen pada analisis hasil ini.

### Tindak lanjut kuota dan preview alias — 7 Desember 2026

- [x] Operator mengonfirmasi preview alias lulus tanpa perubahan. Tidak menjalankan
  apply/recreate untuk memperbaiki alarm alamat yang penyebabnya belum diverifikasi
  ulang oleh monitor; penerimaan target/alias sudah lolos helper pada invocation ini.
- [x] Perbaiki default global di `mail/config/dms/dovecot.cf` dengan
  `quota_storage_size = 1G`, dimuat DMS sebagai local.conf sesudah conf.d.
  Postfix tetap 1073741824 byte; override kuota per akun dipertahankan.
- [x] Tambahkan regression assertion default tepat 1 GiB pada suite policy sebelum
  kuota akun diubah; tambahkan `mail/tests/quota-default.py` untuk fixture khusus.
  Run dari fixture kosong **4 checks PASS**, suite_complete=true, selesai
  **07-12-2026 13:40:32 UTC+07**. Bukti privat `mail/runtime/quota-default/results.json`.
  Default fresh mailbox adalah 1G/1048576 KiB; override akun 2M tetap 2048 KiB
  setelah recreate, data akun dan folder mailbox tetap ada, fresh OAuth IMAP
  berhasil sebelum/sesudah. Semua container fixture dihentikan. Syntax Python
  dan git diff --check lulus; suite policy penuh tidak diulang pada perbaikan ini.
- [ ] Operator memasang perubahan file pada host, recreate hanya mailserver pada
  window yang diterima, kemudian melaporkan default 1G dan quota akun tanpa override
  1048576 KiB. Jangan menimpa/menghapus override individual untuk mengubah default.
- [ ] Jalankan monitor kembali; preview alias yang lulus belum membuktikan delivery,
  sender deny maupun penerimaan alert. Status backup/retensi dan owner/receiver
  tetap harus diselesaikan sesuai hasil probe terbaru. Tidak ada perubahan server
  produksi yang dilakukan agen saat memperbaiki repository dan menguji fixture.
