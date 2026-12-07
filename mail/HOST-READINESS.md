# MAIL-03 — Lembar kapasitas dan pengamatan peak produksi

Status: **belum diterima**. Isi salinan lembar ini dari host mail produksi;
WSL/fixture Docker lokal tidak mewakili host `202.83.121.173`. Snapshot November
yang ada pada checklist membuktikan idle sesaat, bukan kapasitas saat peak.
Jangan memasang paket, menjalankan stress/fio, atau mengirim pesan eksternal
otomatis hanya untuk mengisi lembar ini. Semua command di bawah read-only;
pengujian beban memakai pilot dan window yang disetujui operator.

## Identitas bukti dan baseline

| Field | Hasil operator |
| --- | --- |
| Waktu mulai/selesai UTC, operator, referensi insiden/change | UNSET |
| Host/IP dan penegasan ini host produksi | UNSET |
| Commit/digest infra, mail dan aplikasi yang **running** | UNSET |
| Kapasitas provider | Diberikan pengguna: 2 core / 4 GB RAM |
| CPU terlihat OS, physical core/thread, quota cgroup dan RAM MemTotal | UNSET; snapshot lama: 4 CPU terlihat dan RAM sekitar 3,2 GiB |
| Container/service yang aktif dan limit aktual setelah deploy | UNSET; snapshot lama masih memakai limit sebelum tuning |
| Filesystem/perangkat yang benar-benar menyimpan Docker/mail/runtime | UNSET; snapshot lama: filesystem root 98 GiB, disk virtual 250 GB |
| Rentang beban yang dicakup, jumlah pilot dan konkuren maksimum | UNSET |
| Ambang penerimaan CPU, MemAvailable, PSI, swap dan latency | UNSET — dipilih operator sebelum pilot |

Bedakan kapasitas provider, CPU logical yang terlihat OS dan quota cgroup.
Plafon container bukan reservasi ataupun pemakaian aktual. Jangan menjumlahkan
RSS container lalu menganggap itu seluruh kebutuhan host/cache/kernel.

Review file Compose pada 7 Desember 2026 masih menunjukkan plafon RAM infra
2,625 GiB + mail 1,1875 GiB + btek-docs 2,75 GiB = **6,5625 GiB**, sebelum OS.
CPU caps infra + mail berjumlah 2,95 CPU; aplikasi btek-docs belum diberi CPU caps.
Ini overcommit batas terhadap spesifikasi pengguna 2 core/4 GB, bukan bukti
pemakaian aktual atau OOM. Jika semua service mendekati plafonnya bersamaan,
RAM host tidak cukup: penerimaan wajib berdasarkan peak gabungan, headroom dan
rencana tambah kapasitas/pemisahan service, bukan hanya health saat idle.

Profil kandidat yang sudah disetujui: DMS 1 CPU/1 GiB, Roundcube 0,2 CPU/192 MiB;
Rspamd aktif, ClamAV nonaktif, kuota default 1 GiB/mailbox, pesan total MIME 25 MiB,
strict 100 admission per rolling 60 menit/akun, disk warning/critical 80%/90%.
Jangan menaikkan limit atau mengaktifkan ClamAV tanpa pengukuran baru. Profil ini
harus diterima berdasarkan host, bukan otomatis dianggap cukup.

## Pengambilan sampel read-only di host Ubuntu

Jalankan dari shell host mail. Simpan output privat bertimestamp; bagikan hanya
ringkasan angka/status, bukan env, token, akun, isi mail, atau docker inspect penuh.
Pilih path yang ada; ulangi pada baseline dan selama window pilot yang sama.

```sh
date -u --iso-8601=seconds
getconf _NPROCESSORS_ONLN
lscpu
grep -E 'MemTotal|MemAvailable|SwapTotal|SwapFree' /proc/meminfo
free -b
cat /proc/pressure/cpu /proc/pressure/memory /proc/pressure/io
test ! -r /sys/fs/cgroup/cpu.max || cat /sys/fs/cgroup/cpu.max
docker info --format '{{.DockerRootDir}}'
findmnt -T /var/lib/docker
df -B1 /var/lib/docker /opt/infra/mail/runtime
df -i /var/lib/docker /opt/infra/mail/runtime
docker ps -aq | xargs -r docker inspect --format '{{.Name}} memory_limit={{.HostConfig.Memory}} memory_swap={{.HostConfig.MemorySwap}} nanocpus={{.HostConfig.NanoCpus}} restarts={{.RestartCount}} oom={{.State.OOMKilled}} status={{.State.Status}}'
```

Sesuaikan DockerRootDir/path runtime jika berbeda; kapasitas mount volume dapat
berada di filesystem lain. Jangan menjumlahkan available dua path pada filesystem
yang sama sebagai dua cadangan terpisah. Ambil data time-series di terminal terpisah selama
window yang dicatat (contoh 10 menit; ulangi/extend agar mencakup peak nyata):

```sh
vmstat -w -t 5 121
timeout 600 docker stats --format '{{json .}}'
# Opsional hanya jika sudah tersedia; sampel pertama iostat/vmstat adalah sejak boot.
iostat -dx -t 5 121
```

`timeout` exit 124 normal untuk penghentian sampling; jangan menyimpulkan service
gagal dari kode tersebut. Jika iostat tidak ada, tandai IOPS/latency **belum diukur**,
bukan nol. Block I/O Docker bersifat kumulatif; gunakan delta/waktu untuk laju,
dan jangan menyamakannya dengan IOPS/latency perangkat. Catat PSI berulang selama
window, bukan hanya total kumulatif sejak boot. Jumlah swap terpakai yang stabil
tidak berarti swapping aktif; nilai `si/so` dan tekanan memory lebih relevan.

Sebelum dan sesudah pilot, periksa delta restart/OOM/health serta queue:

```sh
docker compose --env-file /opt/infra/mail/.env -f /opt/infra/mail/compose.yaml -p btek-mail ps
docker compose --env-file /opt/infra/mail/.env -f /opt/infra/mail/compose.yaml -p btek-mail exec -T mailserver postqueue -j
journalctl -k --since '24 hours ago' --no-pager --grep='[Oo]ut of memory|[Oo][Oo][Mm]|[Kk]illed process'
```

Queue/journal dapat mengandung identitas/alamat: simpan privat, isi hanya count,
oldest age dan jumlah event pada lembar. Tidak ada output bukan bukti tidak ada
OOM jika akun tidak mempunyai izin membaca kernel journal. Jangan memakai
`docker compose config` tanpa `--quiet` atau docker inspect penuh untuk laporan.

## Lembar window pengamatan

Isi satu baris per window. Sertakan interval/jumlah sampel; angka peak hanya berlaku
untuk window tersebut. Jangan mengganti nilai yang tidak tersedia dengan 0.

| Window UTC / skenario | Sampel / konkuren | CPU peak / iowait / load | MemAvailable minimum / PSI memory peak / si-so peak | Disk IOPS / await / util peak | DMS dan RC peak RAM / CPU | Delta restart/OOM / health / queue count-age |
| --- | --- | --- | --- | --- | --- | --- |
| Baseline sesudah limit baru diterapkan | UNSET | UNSET | UNSET | UNSET | UNSET | UNSET |
| Fresh SSO/login/inbox serta aktivitas normal aplikasi lain | UNSET | UNSET | UNSET | UNSET | UNSET | UNSET |
| Kirim/terima lokal pilot, antispam dan attachment dalam limit | UNSET | UNSET | UNSET | UNSET | UNSET | UNSET |
| Backup konsisten dan resume (operator, tanpa deploy/renewal bersamaan) | UNSET | UNSET | UNSET | UNSET | UNSET | UNSET |
| Peak penggunaan organisasi yang representatif | UNSET | UNSET | UNSET | UNSET | UNSET | UNSET |

Catat latency fresh login, buka inbox, kirim hingga delivered serta durasi backup/
downtime pada window yang sama. Uji limit/malicious token di lab sesuai suite,
bukan dengan membanjiri production. Jika OOM, service unhealthy, queue tak pulih,
atau tekanan memori/swap berkelanjutan muncul, hentikan penambahan beban dan
investigasi; jangan menaikkan limit melewati RAM host sebagai perbaikan otomatis.

## Pertumbuhan mail, headroom dan backup

| Field | Nilai/bukti |
| --- | --- |
| Jumlah mailbox saat ini / target (awal 1–10), kuota dan override aktual | UNSET |
| Mail-data/state/log/SQLite terpakai, byte dan inode (tanggal awal/akhir) | UNSET |
| Pertumbuhan netto/hari dan periode ukur representatif | UNSET |
| Filesystem total T, used U, available, inode free | UNSET |
| Headroom hingga warning = 0,80 × T − U; hingga critical = 0,90 × T − U | UNSET; jika negatif sudah melewati ambang |
| Hari hingga warning = headroom / pertumbuhan positif harian | UNSET; tidak dapat dihitung jika growth belum diketahui |
| Seed terenkripsi fisik, delta unik per backup, metadata dan ruang prune | UNSET |
| Ruang fisik tersedia/kuota di server backup 202.83.121.172 | UNSET — ukur terpisah sebagai libra pada /home/libra/backups |
| Throughput backup, full/incremental duration, window stop/up dan restore aktual | UNSET |
| Kapasitas cadangan yang diterima serta tindakan tambah disk/RAM/pindah mail | UNSET |

Sepuluh mailbox pada kuota 1 GiB berarti potensi mail hingga sekitar 10 GiB,
bukan reservasi atau proyeksi pertumbuhan. Tambahkan index/state/SQLite/log,
queue, filesystem overhead serta ruang operasi. Jangan menghitung kapasitas dari
ukuran virtual disk 250 GB jika filesystem hanya 98 GiB.

Backup setiap 14 hari dan expiry dua tahun kalender per snapshot sudah dipilih.
Sekitar 53 snapshot terjadwal dapat berada dalam retensi; manual/retry/pending
dapat menambahnya. Restic incremental/dedup: kebutuhan fisik bukan otomatis
ukuran mailbox × jumlah snapshot. Ukur seed + perubahan unik yang dipertahankan
selama retensi + overhead/prune + margin. Penghapusan mail dari inbox tidak segera
mengurangi repository karena snapshot lama masih menyimpan data. Kapasitas backup
dan latency SFTP harus dibuktikan pada server backup, terpisah dari disk mail.

## Penerimaan operator

- [ ] Limit aktual cocok konfigurasi kandidat; perbedaan CPU/RAM OS/provider dijelaskan.
- [ ] Window representatif tercakup, angka/ambang tersedia dan latency diterima.
- [ ] Tidak ada OOM/restart tak terjelaskan atau tekanan swap/PSI berkelanjutan.
- [ ] Disk byte/inode dan proyeksi pertumbuhan sampai jadwal ekspansi diterima.
- [ ] Kapasitas backup dua tahun, window downtime dan restore/RTO dibuktikan.
- [ ] Monitoring/alert disk 80%/90%, backup, queue dan kapasitas diterima owner nyata.
- [ ] Keputusan GO/HOLD, tanggal/operator dan evidence reference: **UNSET**.

Sampai field wajib dan acceptance terisi, MAIL-03 utama tetap terbuka. Jangan
menganggap ruang host cukup hanya dari tiga snapshot idle lama. Kebijakan disposition
mailbox tetap keputusan operator dan terpisah dari retensi snapshot backup.
