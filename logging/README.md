# Logging aplikasi

Taurus menjalankan Loki dengan retensi 7 hari dan Grafana dengan Keycloak SSO. Setiap Docker host menjalankan satu Alloy untuk service Compose yang memilih ikut. Grafana tersedia di `https://monitoring.bteklabs.com`. Agen menulis ke `https://logs-ingest.bteklabs.com/loki/api/v1/push`.

## Alur pengiriman dan pencarian log

Aplikasi mengirim log melalui Alloy di host masing-masing. Operator membuka Grafana di `monitoring.bteklabs.com` untuk mencari log yang tersimpan di Loki.

```mermaid
flowchart LR
    subgraph host1["Docker host 01"]
        api["Aplikasi API"]
        worker["Worker"]
        alloy1["Alloy host 01"]
        api -->|"stdout/stderr + btek.logs=true"| alloy1
        worker -->|"stdout/stderr + btek.logs=true"| alloy1
    end

    subgraph host2["Docker host 02"]
        web["Aplikasi web"]
        alloy2["Alloy host 02"]
        web -->|"stdout/stderr + btek.logs=true"| alloy2
    end

    subgraph taurus["Taurus"]
        subgraph caddy["Caddy"]
            ingest["logs-ingest.bteklabs.com"]
            monitor["monitoring.bteklabs.com"]
        end
        loki[("Loki · penyimpanan log")]
        grafana["Grafana · BTEK Application Logs"]
        ingest -->|"Teruskan log"| loki
        monitor --> grafana
        grafana -->|"Query log"| loki
    end

    alloy1 -->|"HTTPS push + kredensial host 01"| ingest
    alloy2 -->|"HTTPS push + kredensial host 02"| ingest
    operator["Browser operator"] -->|"HTTPS"| monitor
    grafana -.->|"Login SSO"| keycloak["Keycloak · sso.bteklabs.com"]
```

## Deploy lewat GitHub Actions

Di repo btek-infra, buka **Settings → Environments → New environment** dan buat **logging-production**. Workflow membaca Repository Variables dan Repository Secrets `DEPLOY_*` yang sama dengan infra. Isi secret khusus logging di environment ini, lalu jalankan **Actions → Deploy logging → Run workflow** setelah workflow masuk ke default branch. [Konfigurasi deploy bersama](../README.md#konfigurasi-dan-deploy)

### Environment secrets

| Nama | Isi |
|---|---|
| **`LOGGING_GRAFANA_OIDC_CLIENT_SECRET`** | Nilai client secret Keycloak `btek-grafana` di realm `btek`. |
| **`LOGGING_INGEST_USERS`** | Daftar lengkap kredensial ingest. Satu baris `nama-host <hash bcrypt>` per Alloy. Pakai `caddy hash-password` dan samakan nama dengan `BTEK_LOG_HOST`. Perbarui daftar lengkap ini saat menambah atau merotasi host. Simpan password asli di host Alloy masing-masing. |

### Prasyarat dan urutan deploy

1. Siapkan DNS dan client Keycloak sesuai bagian di bawah. Pada taurus, buat direktori runtime milik user deploy. Sesuaikan nama user dan path pada contoh ini.

   ```sh
   sudo install -d -o deploy-apps -m 0700 /opt/infra/logging/runtime /opt/infra/logging/runtime/caddy
   ```

2. Jalankan **Deploy infrastructure** sekali dari revisi yang memuat mount dan network logging. Penerapan pertama membutuhkan recreate Caddy. Gunakan direktori infra yang sama dan pastikan user SSH untuk logging dapat membaca `.env.production` yang sudah ada. Workflow logging memeriksa mount dan network Caddy sebelum mengubah stack.
3. Jalankan **Deploy logging**. Workflow mengirim konfigurasi pusat, memvalidasi Loki, menjalankan Loki dan Grafana, memeriksa readiness dari Caddy, lalu memvalidasi dan me-reload Caddy. Kedua workflow memakai concurrency group yang sama karena berbagi Caddy. Jika gagal setelah perubahan dimulai, workflow mencoba memulihkan konfigurasi Compose dan rute sebelumnya sambil mempertahankan volume. Jika beralih dari stack manual yang masih berjalan, simpan `logging/central/compose.yaml` beserta `logging/central/.env` untuk rollback pertama.
4. Pasang Alloy pada host aplikasi sesuai bagian onboarding. Setelan agen tetap dibuat per host.

## Persiapan Taurus

- Pastikan DNS kedua hostname menunjuk ke Caddy di taurus. Pastikan pengukuran pada beban representatif menunjukkan sekitar 1,25 GiB RAM tersedia serta minimal 20% disk bebas pada filesystem Docker. Mulai dengan satu host aplikasi. Grafana memakai sekitar 249 MiB saat uji startup lokal, sehingga batasnya ditetapkan 384 MiB untuk memberi ruang saat query berjalan.
- Untuk deploy manual, gunakan checkout yang memuat direktori `logging/` di host deployment. Contoh mengasumsikan `/opt/infra`. Pertahankan `logging/runtime/` saat memperbarui checkout.
- Simpan secret di luar checkout. File secret Grafana harus terbaca oleh UID 472 di container. Untuk Docker rootful tanpa user namespace remapping, pemilik file UID 472 dan mode 0400 memenuhi kebutuhan itu. Sesuaikan kepemilikan dengan pemetaan UID jika remapping aktif. File password Alloy harus terbaca oleh root container dan tidak dapat dibaca pengguna lain pada host.

### Keycloak

1. Pada realm `btek`, buat client OpenID Connect `btek-grafana`. Aktifkan **Client authentication** dan **Standard flow**, wajibkan PKCE `S256`, lalu nonaktifkan implicit flow, Direct access grants, Service accounts dan Full Scope Allowed. Set **Valid redirect URIs** persis ke `https://monitoring.bteklabs.com/login/generic_oauth`. Isi secret environment `LOGGING_GRAFANA_OIDC_CLIENT_SECRET`. Untuk deploy manual, simpan nilainya di `/etc/btek-logging/grafana-oidc-secret`.
2. Buat **client roles** `viewer` dan `admin` pada client tersebut. Di dedicated client scope, tambahkan kedua role itu pada **Scope → Assign role**. Tambahkan mapper **User Client Role** dengan Client ID `btek-grafana`, Token Claim Name `grafana_roles`, Claim JSON Type `String`, dan Multivalued aktif. Sertakan claim di ID token, access token dan UserInfo. Biarkan prefix kosong. Tetapkan role hanya pada operator yang berwenang membaca seluruh log pusat. Setidaknya satu operator harus mendapat role `admin`.
3. Dari jaringan container Grafana, buka discovery issuer `https://sso.bteklabs.com/realms/btek/.well-known/openid-configuration` dengan TLS terverifikasi. Cocokkan issuer dan empat endpoint dengan `central/grafana.ini`. Jika routing ke IP publik dari container gagal, perbaiki DNS/routing internal untuk hostname kanonis dan ulangi pemeriksaan.

### Alternatif deploy manual

Dari `/opt/infra`, jalankan langkah berikut setelah menyiapkan perubahan Compose infra pada jendela deploy yang sesuai. Tambahan mount dan network pertama kali membutuhkan recreate Caddy singkat.

```sh
sudo install -d -m 0700 logging/runtime/caddy
docker compose --env-file .env.production up -d --no-deps caddy
cp -n logging/central/.env.example logging/central/.env
docker compose --env-file logging/central/.env -f logging/central/compose.yaml config --quiet
docker compose --env-file logging/central/.env -f logging/central/compose.yaml run --rm --no-deps loki -config.file=/etc/loki/config.yaml -verify-config=true
docker compose --env-file logging/central/.env -f logging/central/compose.yaml up -d
```

- Buat password panjang dan unik untuk setiap host. Jalankan `docker compose --env-file .env.production exec caddy caddy hash-password` secara interaktif dan simpan hasilnya pada `logging/runtime/caddy/ingest.users` dengan mode 0600. Setiap baris berisi nama host yang sama dengan `BTEK_LOG_HOST`, spasi, lalu hash. Simpan password asli hanya di host agen melalui jalur distribusi secret.
- Cek readiness dengan ``docker compose --env-file .env.production exec -T caddy wget -qO- http://loki:3100/ready``. Ulangi sampai mengembalikan ``ready``, lalu pasang `logging/ingress/monitoring.caddy` dan `logging/ingress/logs-ingest.caddy` ke `logging/runtime/caddy/`. Validasi dan reload. Bila validasi gagal, pulihkan file yang terakhir valid sebelum mencoba kembali.

```sh
docker compose --env-file .env.production exec -T caddy caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile
docker compose --env-file .env.production exec -T caddy caddy reload --config /etc/caddy/Caddyfile --adapter caddyfile
```

Ganti hash Caddy dan file password agen dalam satu jendela singkat, lalu validasi dan reload Caddy serta recreate Alloy untuk memasang ulang file secret. Pertahankan nilai `BTEK_LOG_HOST` saat rotasi biasa agar stream lama dan baru tetap mudah ditelusuri.

## Alloy per host dan onboarding aplikasi

Salin direktori `logging/agent` ke setiap Docker host. Salin `.env.example` ke `.env`, isi `BTEK_LOG_HOST` dengan nama unik yang sama dengan username Caddy, dan siapkan file password yang diacu `BTEK_LOG_PASSWORD_FILE`. Masukkan password tanpa newline tambahan. Jalankan berikut dari direktori agen.

```sh
docker compose config --quiet
docker compose run --rm --no-deps alloy validate /etc/alloy/config.alloy
docker compose up -d
docker compose logs --since=5m alloy
```

Alloy memakai socket daemon Docker lokal. Mount read-only melindungi file mount dari perubahan biasa, sementara akses API socket tetap setara dengan akses istimewa pada host. Pertahankan volume posisi saat restart. Jika ingest lama tidak tersedia, periksa log Docker lokal dan ukuran rotasinya.

Gabungkan [contoh label dan rotasi](examples/compose.yaml) ke service Compose yang sudah memiliki image atau build. Tambahkan label pada setiap service web, worker, dan scheduler yang ingin dikoleksi. Service tanpa label atau dengan `btek.logs: "false"` tidak dikoleksi.

| Runtime | Output aplikasi |
|---|---|
| JavaScript | Logger Node.js atau Bun menulis ke stdout/stderr. Untuk frontend SSR, ini termasuk output proses SSR. |
| PHP | Arahkan error log PHP-FPM ke stderr dan aktifkan `catch_workers_output` bila output worker belum muncul. Worker PHP CLI bisa menulis langsung ke stdout/stderr. |
| Go | Arahkan logger ke stdout/stderr. Untuk log JSON gunakan `slog.NewJSONHandler(os.Stdout, nil)` sebagai handler. |

Utamakan satu objek JSON per baris dengan `timestamp`, `level`, dan `message`. Simpan `request_id` di isi log. Hindari menulis token, cookie, payload, atau data pribadi. Pastikan log terlihat di `docker compose logs app`, lalu cek dashboard **BTEK Application Logs** di Grafana berdasarkan project dan service.

## Penerimaan dan rollback

Pada setiap host pilot yang sudah menjalankan Alloy, jalankan `docker compose -f logging/examples/pilot.compose.yaml up -d`. Setelah verifikasi, hentikan fixture dengan `docker compose -f logging/examples/pilot.compose.yaml down`.

- Uji HTTPS dari luar taurus. Jalur push tanpa atau dengan kredensial salah harus mengembalikan 401. Coba juga query Loki dan metode selain POST dengan kredensial agen valid. Keduanya harus mengembalikan 404. Port 3000 dan 3100 tidak dipublikasikan.
- Buka Grafana di browser tanpa sesi sebagai admin, Viewer, serta akun realm tanpa client role. Admin dapat mengelola Grafana, Viewer dapat mencari log tanpa menyunting dashboard, dan akun tanpa role ditolak. Dashboard dan API query juga harus menolak akses anonim. Ulangi login tanpa sesi setelah menghapus role dari akun uji.
- Jalankan marker JS, PHP, dan Go pada dua host aplikasi. Cari marker tiap service dengan label benar. Pastikan service tanpa label dan dengan label false absen. Bandingkan jumlah marker sebelum dan sesudah restart Alloy. Putuskan koneksi ingest sebentar di lingkungan uji dan pastikan aplikasi tetap bekerja serta marker baru masuk setelah koneksi pulih.
- Amati penggunaan RAM dan disk lalu verifikasi penghapusan data melewati 7 hari. Perluas ke host lain setelah proyeksi penggunaan tujuh hari menyisakan minimal 20% ruang bebas.
- Untuk gangguan UI, pindahkan hanya `monitoring.caddy` keluar dari glob runtime, validasi dan reload Caddy. Untuk rollback penuh, hentikan agen, pindahkan kedua file situs keluar dari glob, validasi/reload Caddy, lalu hentikan stack pusat dengan `docker compose stop` menggunakan file Compose pusat. Pertahankan volume dan log lokal. Saat taurus turun, pencarian log pusat ikut berhenti.
