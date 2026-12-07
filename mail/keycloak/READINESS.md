# MAIL-05 — Lembar audit realm btek tanpa perubahan global

Status: **discovery publik lulus; audit admin produksi belum diperiksa**.
Gunakan salinan privat lembar ini untuk bukti operator. Catat hanya boolean,
jumlah, versi, waktu dan referensi change; jangan salin secret, token, email,
user UUID/credential atau export realm penuh ke Git/chat. Semua pemeriksaan adalah
read-only; pembuatan policy/role/client merupakan pekerjaan terpisah.

## Discovery publik

Bukti [discovery-readiness.json](discovery-readiness.json), diperiksa
**7 Desember 2026 07:59:45 UTC+07** melalui GET dari WSL dengan system CA,
tanpa proxy, redirect, bearer token maupun Admin API:

| Pemeriksaan | Hasil |
| --- | --- |
| HTTPS discovery realm btek | HTTP 200, trust/hostname diperiksa client HTTPS |
| Issuer persis https://sso.bteklabs.com/realms/btek | PASS |
| Scope openid/email/profile, Authorization Code dan response code | PASS |
| PKCE S256 | PASS |
| Dukungan client_secret_basic dan client_secret_post | PASS |
| Authorization/token/userinfo/JWKS/logout memakai HTTPS origin issuer dan realm btek | PASS |

Ini metadata dukungan realm saat pemeriksaan, bukan bukti konfigurasi client,
MFA, verified-email, validitas JWT user, uptime jangka panjang atau TLS dari dalam
container produksi. GET discovery tidak meminta password, token atau client secret.
Jangan menafsirkan supported grants sebagai grant yang aktif pada btek-roundcube.

Untuk mengulang GET publik (tidak mengikuti redirect dan tetap memverifikasi CA):

```sh
curl --fail --silent --show-error --noproxy '*' --max-time 15 --proto '=https' \
  https://sso.bteklabs.com/realms/btek/.well-known/openid-configuration
```

Catat waktu serta hasil pemeriksaan issuer/scopes/PKCE/endpoints baru; jangan
mengganti timestamp bukti lama tanpa benar-benar menjalankan pemeriksaan.

## Identitas audit dan batas akses

| Field | Hasil operator |
| --- | --- |
| Tanggal/jam UTC, auditor, referensi bukti privat | UNSET |
| Versi Keycloak dan digest yang benar-benar running | UNSET; versi template bukan bukti runtime |
| Realm enabled/name dan issuer actual | UNSET |
| Principal auditor dan hak read-only yang disetujui | UNSET |
| Hak provisioning mail terpisah dari auditor/admin umum | UNSET |
| Kebijakan email/MFA yang disetujui, pemilik dan tanggal keputusan | UNSET |

Gunakan admin yang sudah diberi akses sesuai kebijakan organisasi. Jika akses
read-only tidak cukup, catat **NOT_VISIBLE / NOT_CHECKED**, bukan PASS atau absent.
Jangan memberi realm-admin/manage-realm/manage-users kepada provisioning principal
mail agar audit menjadi mudah. Jangan menguji least privilege dengan percobaan
PUT/DELETE pada client produksi lain; review effective permission read-only dan
gunakan bukti penolakan pada fixture terisolasi MAIL-20/24.

## Pemeriksaan konfigurasi actual di Admin Console

| Area / yang diperiksa | Bukti minimum / hasil yang diperlukan | Actual / keputusan |
| --- | --- | --- |
| Realm global | Enabled, registrationAllowed, loginWithEmailAllowed, resetPasswordAllowed, verifyEmail, duplicateEmailsAllowed, editUsernameAllowed | UNSET; jangan mengubahnya dalam audit |
| User Profile / canonical identity | Siapa yang boleh mengedit email; validasi format/unik/case, sumber federation/IdP, email alias dan mapping email upstream | UNSET |
| Verifikasi kepemilikan | verifyEmail/required action/IdP trust yang benar-benar diterapkan; SMTP verification channel tersedia dan terkirim ke pemilik alamat | UNSET; claim email_verified saja bukan enforcement |
| User pilot | Enabled, email canonical cocok mailbox, emailVerified=true, hanya user yang disetujui mendapat mail-user | UNSET; catat agregat/status, bukan PII |
| Duplicate/alias collision | Tidak ada dua subject yang login ke mailbox kanonis/alias yang sama; case-folding dan federation ikut diperiksa | UNSET; jumlah collision dan scope audit |
| Browser authentication flow | Binding realm dan override client, step/conditional OTP/WebAuthn, alternatif yang dapat melewati MFA | UNSET |
| MFA policy | Jenis faktor yang diwajibkan untuk mail, enrollment/recovery, exception/break-glass dan flow yang benar-benar memaksakannya | UNSET — keputusan operator, bukan asumsi |
| Token/session | Access-token lifespan actual, client override, SSO/client idle/max dan refresh behavior | UNSET; catat satuan dan waktu revocation yang diterima |
| Provisioning authorization | Query-clients + FGAP v2 view/manage/map-roles-client-scope hanya UUID btek-roundcube; scope email/profile bootstrap oleh operator | UNSET; cocokkan [runbook provisioning](README.md) |
| Client btek-docs | Baseline konfigurasi/flow user dan snapshot ringkasan sebelum/sesudah mail, owner realm fields | UNSET; jangan membaca secret client lain |

Realm btek dipakai bersama btek-docs. Script provisioning btek-docs memiliki
pengaturan realm global yang tercantum pada [README](README.md#coexistence-with-btek-docs).
Jangan menjalankan provisioning/import realm untuk memperoleh baseline audit.
Perubahan verifyEmail, User Profile, duplicateEmails atau authentication flow
dapat memengaruhi aplikasi lain dan memerlukan keputusan owner serta regresi.

## Pemeriksaan client mail actual (setelah client tersedia)

- [ ] Client btek-roundcube unik, enabled, confidential/client-secret, Authorization
  Code aktif; implicit/direct grants/service accounts dan Full Scope Allowed off.
- [ ] Redirect tepat `https://webmail.bteklabs.com/index.php/login/oauth`, origin
  tepat webmail dan logout root sesuai policy, tidak ada wildcard; PKCE S256 wajib.
- [ ] Default email/profile, scope minimum openid email profile; mappers khusus
  client untuk sub/email/email_verified dan mail_access, tidak mengubah shared scope.
- [ ] mail_access hanya menghasilkan mail-user bagi user yang diberi role client
  tersebut; bukan hardcoded claim untuk seluruh user atau role realm yang terlalu luas.
- [ ] Issuer, azp, algorithm RS256, kid/JWKS, signature, exp dan claim diuji dengan
  Dovecot; audience/role behavior sesuai implementasi yang diuji, bukan token decode saja.
- [ ] EmailVerified tidak dianggap telah ditegakkan oleh Dovecot: config saat ini
  memeriksa mail_access; verified-email/uniqueness/admin-managed email harus dijaga
  saat pemberian role dan di IdP. Akun unverified/alias/collision tidak diberi akses.
- [ ] Secret hanya dibandingkan/dikelola melalui kanal privat; provisioning mail
  tidak merotasi secret existing dan tidak mengubah btek-docs.

Jangan menyimpan JWT hasil pilot. Decode di lingkungan operator hanya jika perlu,
laporkan status claim dan kesesuaian, bukan token/body atau alamat user. Cek
signature dan akses mail nyata; decode tanpa signature bukan bukti validitas.

## Bukti fungsional dan keputusan MFA/revocation

| Skenario | Hasil yang dicatat tanpa PII | Actual |
| --- | --- | --- |
| User pilot verified + role mail + canonical mailbox | Fresh login, inbox, send/receive dan refresh setelah expiry berhasil | UNSET |
| User tanpa role / belum verified / mailbox tidak sesuai | Ditolak pada gate yang disebut jelas; tidak memperoleh akses mailbox lain | UNSET; uji negatif di lab terlebih dulu |
| MFA enrollment dan login | Flow/override yang tepat benar-benar menuntut faktor tambahan sesuai policy; recovery diuji owner | UNSET |
| Role removal / user disable / logout | Token lama sampai exp dan sesi IMAP established diamati; kick/hold sesuai lifecycle | UNSET |
| Shared realm regression | btek-docs fresh login/session tetap berfungsi setelah perubahan mail | UNSET |

MFA saat login browser tidak memaksa faktor baru pada setiap IMAP/SMTP OAuth
authentication atau refresh. Local JWT validation Dovecot juga tidak memberikan
revocation seketika: token lama dapat dipakai sampai exp, sesi IMAP dapat bertahan
lebih lama. Catat window yang diterima dan langkah kick/stop/recreate pada
[lifecycle](../MAILBOX-OPERATIONS.md), bukan hanya hasil logout web.

- [ ] Kebijakan email ownership/uniqueness/admin edit dan MFA diterima owner.
- [ ] Hak provisioning mail terbatas dan credential auditor dipisahkan.
- [ ] Semua data actual dan bukti fungsional yang relevan tersedia; NOT_VISIBLE
  tidak dianggap lulus. Tidak ada perubahan global realm dalam audit ini.
- [ ] Keputusan GO/HOLD, tanggal/operator dan referensi evidence: **UNSET**.

Sampai bagian admin dan acceptance diisi, MAIL-05 utama tetap terbuka. Bukti lokal
MAIL-20/24 dan discovery publik tidak menggantikan inspeksi policy produksi.
