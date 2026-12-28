# Roundcube security update — CVE-2026-119618

Target: Roundcube 1.7.5 → 1.7.7 (`apache`), Apache 2.4.72-1~deb13u1, PHP 8.4.29.

- [x] Verifikasi digest resmi `sha256:3419ba24025fb25005f9721d43d055e4d8eaa4b5fd56fa8afb9c0c4869e9f1b4` dan paket Apache pada image linux/amd64 melalui Docker Registry dan container uji tanpa jaringan.
- [x] Review perubahan upstream 1.7.5–1.7.7. Perbandingan tidak menunjukkan perubahan file migrasi SQL SQLite, tetapi ada perubahan OAuth dan updater.
- [x] Jalankan suite `mail/tests/deployment.py` pada snapshot commit `7b1fb80` dengan digest kandidat dan nama project fixture unik. Hasil 17/17 lulus, termasuk Compose/preflight, lock backup/TLS, checkpoint dan preservasi volume, rollback simulasi, serta probe SQLite pada image baru.
- [x] Ganti hanya digest service Roundcube di `mail/compose.yaml` dan verifikasi diff (commit `2c395e9`, satu baris berubah).
- [ ] Operator: catat digest running dan schema, buat backup terenkripsi yang lengkap, lalu uji restore dari snapshot ke volume lab baru dengan image lama dan migrasi image kandidat. Uji fresh SSO/refresh, inbox, send/receive, kontak/preferences dan kompatibilitas rollback.
- [ ] Operator: jalankan workflow Deploy mail pada ref yang direview dalam maintenance window. Workflow merecreate mailserver dan Roundcube. Verifikasi health kedua service, queue, TLS, SSO dan fungsi pengguna.
- [ ] Operator: lampirkan bukti Apache baru untuk resolusi SecurityScorecard.

Digest sebelum upgrade: `sha256:a6ef4cff166b5e2056238bb400ca84210bd796c83d859495ab67e60101ff2c55`.

Ikuti [runbook deployment/rollback](../mail/DEPLOY-OPERATIONS.md#upgrade-image-dan-rollback) dan [backup](../mail/BACKUP-OPERATIONS.md). Checkpoint kode/env tidak menggantikan backup. Jika schema/state setelah upgrade belum terbukti kompatibel, hentikan trafik yang terdampak dan lakukan restore snapshot pra-upgrade ke volume baru sebelum cutover. Jangan downgrade image pada volume yang tidak kompatibel.

Referensi: [Debian CVE-2026-119618](https://security-tracker.debian.org/tracker/CVE-2026-119618), [Roundcube releases](https://github.com/roundcube/roundcubemail/releases), [perbandingan 1.7.5–1.7.7](https://github.com/roundcube/roundcubemail/compare/1.7.5...1.7.7).
