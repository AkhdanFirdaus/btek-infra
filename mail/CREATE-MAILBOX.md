# Membuat email baru

Panduan operator untuk deployment di `/opt/infra/mail`, project `btek-mail`.
Contoh alamat adalah `nama.baru@bteklabs.com`; ganti dengan alamat yang disetujui.
Pembuatan user Keycloak, mailbox DMS, dan pemberian role adalah tiga tindakan
terpisah. Pengguna login menggunakan Keycloak; password lokal mailbox disimpan
operator dan tidak diberikan kepada pengguna.

## 1. Pastikan layanan siap

Jalankan command di **server mail**, melalui SSH, bukan di WSL laptop:

```sh
cd /opt/infra/mail
MAIL_ADDRESS=nama.baru@bteklabs.com

docker compose --env-file .env -f compose.yaml -p btek-mail config --quiet
docker compose --env-file .env -f compose.yaml -p btek-mail ps -a

dms() {
  docker compose --env-file .env -f compose.yaml -p btek-mail exec -T mailserver "$@"
}
```

Mailserver dan Roundcube harus berjalan dan sehat. Pastikan HTTPS
`https://webmail.bteklabs.com` sudah dapat dibuka serta SSO berfungsi untuk pilot.
Jika `ps` kosong atau layanan gagal, selesaikan [deployment](DEPLOY-OPERATIONS.md)
lebih dahulu. Jangan membuat akun sebagai cara memperbaiki TLS/Caddy.

Catat owner permintaan, persetujuan onboarding, identitas pemilik, alamat kanonis,
kuota, alias bila ada, serta hasil pemeriksaan secara privat mengikuti
[record lifecycle](MAILBOX-OPERATIONS.md#required-decision-and-change-record).
Keputusan offboarding yang belum ditetapkan tetap UNSET; pembuatan akun ini tidak
menetapkan hapus/arsip/forward otomatis atau kebijakan retensi baru.

## 2. Pastikan alamat belum dipakai

Periksa akun asli, alias dan pembatasan yang sudah ada:

```sh
dms sh -c 'cut -d "|" -f1 /tmp/docker-mailserver/postfix-accounts.cf'
dms setup alias list
dms setup email restrict list send
dms setup email restrict list receive
```

Periksa juga inventaris alamat reserved/retired dan user Keycloak, termasuk akun
disabled/federated. Gunakan alamat lowercase dan pastikan satu mailbox mempunyai
satu pemilik identitas. Alamat yang merupakan alias bukan mailbox baru;
`doveadm user` dapat berhasil untuk alias sehingga bukan bukti akun asli.
Jika alamat sudah ada, periksa pemiliknya; jangan mengulang `email add`, mereset
password, menghapus akun, atau mengambil alih alamat untuk mengatasi benturan.

## 3. Siapkan identitas Keycloak

Pada realm **btek**, cari identitas orang tersebut dan catat UUID-nya secara privat.
Gunakan user existing jika sudah ada agar akses btek-docs tetap pada identitas yang
sama. Jika benar-benar pengguna baru, admin yang berwenang membuat user melalui
prosedur identitas organisasi, termasuk enrollment password/MFA yang disetujui.

Pastikan user enabled, email persis sama dengan `$MAIL_ADDRESS`, unik, dan
kepemilikannya benar-benar telah diverifikasi. Jangan sekadar menandai
`Email verified` tanpa bukti kepemilikan. Untuk alamat baru yang belum menerima
email, gunakan prosedur verifikasi operator yang disetujui; jangan bergantung
pada pesan verifikasi ke mailbox yang belum siap.

Pastikan pengguna tidak dapat mengubah email kanonis sendiri sesuai policy
[realm readiness](keycloak/READINESS.md). Perubahan policy realm dikoordinasikan
admin karena realm dipakai aplikasi lain. **Biarkan role mail belum diberikan**
sampai mailbox dan pemeriksaan berikutnya selesai. Script provisioning client
bukan alat untuk membuat user/mailbox.

## 4. Buat mailbox melalui CLI interaktif

Pada shell server yang sama:

```sh
docker compose --env-file .env -f compose.yaml -p btek-mail \
  exec mailserver setup email add "$MAIL_ADDRESS"
```

Masukkan password lokal acak dari password manager pada prompt tersembunyi.
Password tidak ditulis sebagai argumen command, tidak memakai password Keycloak,
dan tidak dibagikan kepada pengguna. Simpan credential sesuai prosedur operator.
Command ini memakai terminal interaktif; helper `dms` dengan `-T` tidak dipakai
untuk langkah prompt password.

Tidak diperlukan restart/recreate seluruh stack hanya untuk menambah mailbox.
Tunggu sinkronisasi akun DMS dan periksa hasilnya pada langkah berikutnya.

## 5. Tetapkan kuota dan verifikasi

Default awal yang disetujui adalah **1 GiB per mailbox**:

```sh
dms setup quota set "$MAIL_ADDRESS" 1G
dms doveadm user "$MAIL_ADDRESS"
dms doveadm quota get -u "$MAIL_ADDRESS"
```

Tunggu sampai userdb dan kuota cocok; perubahan dapat diterapkan secara asinkron.
Pada versi yang diuji, limit STORAGE 1 GiB tampil sebagai **1048576 KiB**.
Gunakan `doveadm quota get`, bukan `setup quota get`. Jangan mengulang pembuatan
akun jika sinkronisasi belum selesai; periksa health/log secara privat.

Jika perlu alias, ikuti [prosedur alias](MAILBOX-OPERATIONS.md#receiving-aliases-and-sender-permission-are-separate-decisions).
Alias dapat memberi izin envelope send-as dan akses OAuth ke mailbox target.
Receive-only memerlukan sender deny, recreate terjadwal dan uji negatif sesuai
runbook tersebut; jangan memberikan alias sebagai email user Keycloak lain.

## 6. Berikan role akses mail paling akhir

Pada user Keycloak yang UUID-nya telah diverifikasi, buka role mapping dan
assign **client role** berikut:

```text
Client: btek-roundcube
Role:   mail-user
```

Role realm bernama mirip atau role client btek-docs tidak menggantikannya.
Jangan memberikan role berdasarkan domain email saja. Sebelum grant, pastikan
alamat masih merupakan akun FILE asli milik user, bukan alias atau alamat yang
berbenturan. Pemberian role tidak membuat mailbox secara otomatis.

## 7. Uji sebagai pengguna

Gunakan sesi browser baru/private agar token lama tidak menutupi perubahan role:

1. Buka `https://webmail.bteklabs.com`, login menggunakan **akun Keycloak**, dan
   selesaikan MFA sesuai policy.
2. Pastikan inbox terbuka dan alamat pengirim kanonis benar.
3. Kirim pesan uji ke alamat sendiri atau mailbox pilot lokal lain, lalu balas
   dari mailbox tersebut; periksa pesan benar-benar diterima.
4. Pastikan kuota tampil/terbaca benar dan alias, bila ada, mengikuti izin yang
   disetujui. Uji send-as yang dilarang sesuai runbook alias.
5. Pastikan sesi dapat refresh setelah token kedaluwarsa. Untuk user existing,
   periksa akses btek-docs tetap berfungsi.

Pengiriman/penerimaan eksternal baru diuji setelah DNS/PTR/SPF/DKIM/DMARC dan
delivery produksi diterima. Login menggunakan password lokal mailbox tidak
didukung oleh konfigurasi OAuth ini.

## 8. Catat penyelesaian atau tangani kegagalan

- [ ] Identitas/email unik dan kepemilikannya terverifikasi; policy MFA diperiksa.
- [ ] Akun FILE asli dibuat, kuota terbaca benar, dan alias/sender policy cocok.
- [ ] Client role mail-user diberikan pada user yang benar.
- [ ] Fresh login, inbox, kirim/terima lokal serta refresh berhasil.
- [ ] Hasil dicatat privat; pengguna diberi URL webmail dan cara login Keycloak.

Jika verifikasi gagal, tahan penyerahan akun dan cabut grant mail yang baru dibuat
sesuai [prosedur revocation](MAILBOX-OPERATIONS.md#mail-22--offboarding-and-access-revocation).
Menghapus role saja tidak langsung mematikan JWT lama atau sesi IMAP established.
Pertahankan mailbox/data untuk investigasi; jangan menghapusnya sebagai retry.
