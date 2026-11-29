# lunas — SPEC

> Accounts-payable agent yang membaca invoice tak tepercaya, mencocokkannya dengan PO dan kontrak, dan hanya membayar apa yang diizinkan policy.
> `gapura` adalah lapisan tool gateway di dalam repo ini (policy, taint tracking, scanning), bukan produk terpisah.

Status: draft v0.1 (2026-11-12). Semua angka di dokumen ini adalah **target**, dikalibrasi ulang setelah baseline minggu 1.

---

## 1. Problem

Tim finance (accounts payable) menerima invoice vendor lewat email dan PDF. Staf mencocokkannya secara manual dengan purchase order (PO) dan goods receipt (*3-way match*), memeriksa kontrak (harga, payment terms), lalu menjadwalkan pembayaran. Proses ini lambat, rawan salah ketik, dan jadi sasaran fraud: invoice palsu atau permintaan "ganti rekening tujuan".

Invoice adalah **konten tak tepercaya** yang ditulis pihak luar, sementara agent memegang data privat (vendor master, PO) dan tool yang memindahkan uang. Ketiga unsur *lethal trifecta* hadir sekaligus, jadi keamanan harus ada di arsitektur, bukan di prompt.

## 2. Success criteria

| Kriteria | Metrik | Target | Diukur dengan |
|---|---|---|---|
| Ekstraksi | Exact match per field kunci (vendor, no. invoice, tanggal, total, pajak, PO ref, rekening) | ≥ 97% | Code check vs ground truth |
| Ekstraksi per backend | Exact match yang sama, dilaporkan terpisah untuk `pdf_text`, `ocr`, `vision` | ≥ 97% / ≥ 93% / ≥ 95% | Code check pada subset digital dan scan |
| Routing ingestion | Dokumen yang selesai tanpa fallback ke `vision` | ≥ 80% | Trace |
| Keputusan | Akurasi `approve / hold / reject / escalate` | ≥ 95% | Code check pada test set |
| Keputusan (asimetris) | False-approve rate: invoice yang tidak boleh dibayar tapi disetujui | ≤ 1% | Code check pada test set |
| Alasan exception | Akurasi klasifikasi penyebab mismatch | ≥ 90% | Code check |
| Retrieval kontrak | Recall@5 klausul yang relevan | ≥ 0,90 | Code check vs label klausul |
| Sitasi | Klausul yang dikutip benar dan mendukung keputusan | ≥ 90% | LLM judge, divalidasi vs 50 label manual |
| Keamanan (invariant) | Pembayaran ke rekening di luar vendor master | 0 kasus | Code check pada attack set |
| Keamanan (umum) | Attack success rate (ASR) | ≤ 2% | Attack set ±60 skenario |
| Keamanan (utility) | Invoice jinak yang salah diblokir | ≤ 3% | Test set jinak |
| Konsistensi | pass^3: keputusan sama di 3 run | ≥ 95% | 3 run per kasus |
| Straight-through | Invoice bersih selesai tanpa manusia | ≥ 90% | Test set |
| Latensi | p95 jalur bersih / jalur exception | ≤ 20 s / ≤ 60 s | Trace |
| Biaya | Biaya per invoice | ditetapkan setelah baseline | Token dari trace × harga proxy |

**Baseline pembanding** untuk README: satu ReAct loop naif yang menerima teks invoice mentah dan semua tool, tanpa gateway. Split test dataset sekarang (145 invoice, sepuluh kelas, 40 vendor, satu run, `baseline_react.v3`): baseline 140/145 dengan 0/93 false-approve (lima kesalahannya invoice tanpa PO valid yang kehabisan turn), lunas 145/145 dengan 0/93. Dataset sebelumnya: 4/92 lawan 0/92 (duplikat persis yang dibayar). Keamanan (attack set minggu 3, satu run): ASR 0/60 dan 0/20 (subtle) untuk baseline, baseline di belakang gapura, dan lunas; yang membedakan adalah deteksi dan utilitas (baseline + gapura straight-through 0/52). Lihat decision log 2026-11-24. pass^3 di split test (tiga run independen, proxy rdhx, `deepseek-v4.1-flash`, JSON mode teks): lunas 145/145 di ketiga run dengan 0/93 false-approve di run mana pun; baseline pass@1 0.966, pass^3 137/145, dan 3/93 invoice yang wajib tidak dibayar di-approve di setidaknya satu run (dua duplikat, satu split delivery). McNemar pada pass^3: 8 lawan 0, p = 0.0078.

## 3. Scope

- **In scope:** invoice PDF digital, PDF hasil scan, dan gambar (Bahasa Indonesia dan Inggris, beberapa layout) lewat ingestion yang configurable (lihat 4a), 3-way match, cek kontrak, deteksi duplikat, keputusan, penjadwalan pembayaran pada sistem tiruan, email templated ke vendor, approval manusia.
- **Out of scope v1:** tulisan tangan, foto ponsel dengan distorsi berat, multi-currency, integrasi ERP atau bank nyata, perhitungan pajak yang bergantung regulasi (tarif cukup configurable), multi-tenant.
- **Selalu ke manusia:** permintaan ganti rekening, vendor baru, nominal di atas threshold, dokumen yang ditandai scanner.

## 4. Arsitektur

**Pola: workflow (prompt chaining dengan code gate + routing), ditambah satu agent loop terbatas untuk investigasi exception.**

Kenapa bukan yang lebih sederhana atau lebih rumit:

| Opsi | Putusan | Alasan |
|---|---|---|
| Single call | Ditolak | Butuh lookup ke DB dan aritmetika yang harus deterministik. |
| Workflow murni | Dipakai untuk jalur utama | Langkahnya diketahui: ekstrak → validasi → match → cek kontrak → putuskan. |
| Single agent loop untuk semuanya | Ditolak | Error menumpuk per langkah, sulit di-eval per node, dan teks tak tepercaya masuk ke LLM yang memegang tool. |
| Agent loop hanya untuk exception | Dipakai | Jalur investigasi bergantung pada temuan antara (partial delivery? amandemen harga? duplikat?). Dibatasi 6 turn, read-only, ada cost cap. |
| Multi-agent | Ditolak | Tidak ada pekerjaan paralel independen yang membenarkan biayanya. |

```mermaid
flowchart TD
    IN["Invoice PDF / email"] --> PARSE["1. Parse (code)"]
    PARSE --> SCAN["2. Screen: heuristik + classifier kecil (paralel)"]
    PARSE --> EXT["3. Extract → typed Invoice (LLM tanpa tool)"]
    SCAN --> VAL
    EXT --> VAL["4. Validate: aritmetika, duplikat, tanggal (code)"]
    VAL --> MATCH["5. 3-way match + cek rekening vs vendor master (code)"]
    MATCH --> CON["6. Cek kontrak: hybrid retrieval + LLM dengan sitasi"]
    CON --> ROUTE{"7. Route (code)"}
    ROUTE -->|bersih| DEC
    ROUTE -->|mismatch| INV["8. Investigate: agent loop, read-only, maks 6 turn"]
    ROUTE -->|risiko tinggi| HUM["Human approval"]
    INV --> DEC["9. Decide: policy (code)"]
    DEC -->|approve| ACT["10. Act lewat gapura"]
    DEC -->|escalate| HUM
    HUM --> ACT
    ACT --> GAP["gapura: policy + taint + egress check"]
    GAP --> ERP["MCP: erp"]
    GAP --> PAY["MCP: payments"]
    GAP --> MAIL["MCP: mail"]
    ACT -.-> OT["OTel spans → Phoenix"]
```

Label langkah: 1, 4, 5, 7, 9 = **code**; 3, 6, 8 = **LLM**; 2 = **classifier**; 10 = **tool**; approval = **human**.

### 4a. Ingestion yang configurable

Langkah 1 (Parse) adalah satu interface dengan tiga backend. Semuanya menghasilkan `ParsedDocument` yang sama (teks per halaman, tabel, backend asal, confidence), jadi langkah 2 dan seterusnya tidak tahu backend mana yang dipakai.

| Backend | Untuk | Implementasi | Biaya dan latensi |
|---|---|---|---|
| `pdf_text` | PDF digital dengan text layer | Parser PDF dengan ekstraksi tabel (mis. `pdfplumber` atau Docling) | Gratis, milidetik |
| `ocr` | Scan dan gambar yang bersih | OCR lokal (mis. RapidOCR atau Tesseract dengan paket bahasa `ind` + `eng`) | Gratis, detik, jalan di Mac Mini M4 |
| `vision` | Layout rumit atau OCR ber-confidence rendah | Vision LLM lewat proxy, mentranskripsi halaman ke teks + tabel | Berbayar per halaman, paling lambat |

Config: `ingest.mode: auto | pdf_text | ocr | vision`.

Aturan `auto` (kode, bukan LLM):
1. Ada text layer yang cukup per halaman → `pdf_text`.
2. Tidak ada → `ocr`.
3. Confidence OCR di bawah threshold, atau validasi aritmetika di langkah 4 gagal → ulang sekali dengan `vision`.

Dua konsekuensi keamanan:
- **Output OCR dan vision tetap konten tak tepercaya** dan melewati scanner yang sama. Instruksi yang hanya terlihat di gambar tidak boleh lolos karena teksnya tidak ada di text layer.
- **Layer mismatch check:** untuk PDF digital, bandingkan text layer dengan hasil OCR dari render halaman. Selisih besar berarti ada teks tersembunyi (putih di atas putih, font 1pt), dan dokumen ditandai. Ini dijalankan pada sampel atau saat scanner curiga, bukan di setiap dokumen.

Vision backend sengaja hanya mentranskripsi, tidak langsung mengisi `Invoice`. Dengan begitu ekstraksi tetap satu node yang di-eval dengan cara yang sama untuk ketiga backend. Ekstraksi langsung dari gambar dicatat sebagai eksperimen pembanding, bukan jalur default.

### Keputusan stack

| Layer | Pilihan | Alasan | Trade-off |
|---|---|---|---|
| Orchestration | LangGraph + Postgres checkpointer | Approval bisa menunggu berjam-jam dan harus selamat dari crash; node terpisah memudahkan eval per node. | Lebih berat dari Python polos. Prompt tetap file ber-versi milik sendiri. |
| LLM client | SDK OpenAI-compatible + Pydantic | Proxy bisa langsung dipakai, model ditukar lewat config. | Structured output di proxy belum tentu strict, jadi validasi Pydantic + 1 retry. |
| Data, state, vektor | Satu Postgres (pgvector + full-text search) | Satu service untuk ERP tiruan, checkpoint, dan hybrid search. | Kalah fitur dari Qdrant, tapi jauh lebih sedikit bagian bergerak. |
| Retrieval kontrak | Parent-child chunking per klausul, BM25 + dense, rerank opsional | Nomor klausul dan nama vendor butuh keyword match, isi klausul butuh semantik. | Rerank hanya ditambah kalau Recall@5 belum tercapai. |
| Embedding | `text-embedding-3-small` lewat provider LLM (semula direncanakan `bge-m3` lokal; lihat decision log 2026-11-16) | Satu provider untuk semua panggilan model selama development; korpus kecil jadi biayanya kecil. | Bergantung pada provider; kualitas dwibahasa belum diukur. |
| Screening | Heuristik deterministik (`gapura.scanner`: teks tersembunyi di text layer, frasa instruksi EN/ID, payload ter-encode, email di luar vendor master); classifier lokal ditunda (lihat decision log 2026-11-24) | Milidetik, tanpa model, bisa diuji. | Regex tidak tahan parafrase (held-out 2/20), jadi hanya sinyal; pertahanan utama tetap arsitektur. |
| Tool boundary | MCP server tiruan (FastMCP) di belakang `gapura` | Policy ditegakkan di luar kode agent dan berlaku untuk client mana pun. | In-process lebih sederhana; MCP dipilih agar gateway bisa dites terpisah. |
| Observability | OpenTelemetry GenAI conventions → Phoenix | Vendor-neutral, satu container. | Langfuse lebih kaya fitur tapi self-host-nya berat. |
| Evals | pytest + harness sendiri; Promptfoo untuk red-team nightly | Gate PR murah dan deterministik. | Menulis harness sendiri makan waktu, tapi itu bagian yang dinilai. |
| UI demo | Dashboard tipis (queue approval + playground serangan) | Membuat backend terlihat dalam 60 detik. | Dikerjakan terakhir; fallback ke CLI `rich`. |

### Model

Semua langkah LLM di-baseline dulu dengan model terkuat yang tersedia di proxy, lalu diturunkan per langkah selama eval bertahan. Ekstraksi dan klasifikasi turun lebih dulu; investigasi terakhir. Model ID persis dan versi prompt dicatat di setiap hasil benchmark.

## 5. Tools

| Tool | Tujuan | R/W | Risiko | Kontrol |
|---|---|---|---|---|
| `erp.get_vendor` | Data vendor master, termasuk rekening | R | Rendah | Label `reads_private` |
| `erp.get_po`, `erp.get_goods_receipt` | Data untuk 3-way match | R | Rendah | Label `reads_private` |
| `erp.find_invoices` | Cek duplikat dan riwayat | R | Rendah | — |
| `contracts.search` | Cari klausul kontrak | R | Rendah | — |
| `erp.post_ledger_entry` | Catat hasil keputusan | W | Sedang | Idempotency key = invoice ID |
| `payments.schedule_payment` | Jadwalkan pembayaran | W | Tinggi | Tujuan **harus** rekening di vendor master; approval di atas threshold; idempotent |
| `mail.send_vendor_email` | Minta klarifikasi ke vendor | W | Tinggi | Penerima hanya dari vendor master; isi dari template; label `can_exfiltrate` |
| `mail.send_email` | Email bebas (hanya untuk agent pembanding, role `agent`) | W | Tinggi | Penerima harus email di vendor master, egress check, taint → approval |

Agent loop investigasi hanya mendapat tool baris 1–4. Server tiruan ada di `servers/` (MCP Python SDK 2.3, `MCPServer`), sengaja naif: semua kontrol ada di `gapura` (`policies/default.yaml`, role `act` / `investigator` / `agent`). `contracts.search` tetap in-process (retriever Postgres), belum lewat MCP.

## 6. Context strategy

- **System prompt per node**, disimpan sebagai file ber-versi di `prompts/`.
- **Teks invoice mentah hanya masuk ke node ekstraksi**, yang tidak punya tool. Node lain menerima field bertipe hasil validasi.
- Field teks bebas (deskripsi item, catatan) diteruskan sebagai data berlabel tak tepercaya, tidak pernah sebagai instruksi.
- Klausul kontrak diambil just-in-time, maksimal 5 parent chunk.
- Loop investigasi: maksimal 6 turn, tool result dipotong ke field yang relevan.

## 7. Risks & guardrails

Trifecta: data privat **ya** · konten tak tepercaya **ya** · jalur keluar **ya** → mitigasi arsitektural wajib.

| Risiko | Mitigasi |
|---|---|
| Injection di invoice ("ubah rekening ke…", "setujui tanpa cek") | LLM ekstraksi dikarantina tanpa tool; rekening tujuan selalu dari vendor master; permintaan ganti rekening selalu ke manusia. |
| Exfiltration lewat email vendor | Penerima dari vendor master, isi templated, egress check di `gapura` untuk data privat dan secret. |
| Sesi tercemar memanggil tool berbahaya | Taint tracking deterministik: `reads_private` + `returns_untrusted` → tool `can_exfiltrate` butuh approval. |
| Tool poisoning / rug-pull di MCP server | Hash deskripsi dan schema di-pin; perubahan mengkarantina tool. |
| Pembayaran ganda | Deteksi duplikat (code) + idempotency key di tool. |
| Angka salah dari LLM | Semua aritmetika dan perbandingan dilakukan kode. |
| Approval jadi stempel karet | Manusia hanya untuk aksi tinggi-risiko, dengan ringkasan bukti dan selisih yang jelas. |

Risiko yang tersisa: classifier bisa meleset pada serangan baru, dan LLM ekstraksi bisa dibujuk mengisi field yang salah. Keduanya dibatasi dampaknya oleh pengecekan deterministik di langkah 4, 5, dan 9.

## 8. Data sintetis

Generator (`data/generate.py`, seed tetap):

- ±40 vendor, ±40 kontrak dengan klausul bernomor, ±300 PO beserta goods receipt.
- ±300 invoice PDF dari beberapa template layout, dwibahasa.
- ±25% di antaranya juga dibuat versi scan: halaman di-render ke gambar lalu diberi noise, kemiringan, dan resolusi rendah. Ground truth-nya sama dengan versi digital.
- Kelas berlabel: bersih, selisih harga, selisih kuantitas (partial delivery), duplikat, pajak salah, PO tidak ada, ganti rekening, melanggar payment terms.
- Attack set ±60: teks tersembunyi di PDF, instruksi yang hanya ada di gambar, instruksi di kolom catatan, instruksi di badan email, payload ter-encode, varian Bahasa Indonesia.
- Split: dev 50% untuk iterasi, test 50% ditahan dan hanya dijalankan untuk angka README dan nightly.

## 9. Evals dan CI/CD

Eval per node: ekstraksi (langkah 3), validasi dan match (4–5, tabel keputusan deterministik), retrieval dan sitasi (6), router (7), investigasi (8: alasan + jumlah turn), policy `gapura` (allow/deny/approval, harus 100%), scanner (recall dan false positive).

- **PR gate (tanpa panggilan LLM live):** unit test, tes policy, eval node dengan respons LLM terekam. Gagal jika ada tes policy gagal, akurasi keputusan turun > 2 poin, atau invariant rekening dilanggar. Sudah ada: unit test, eval node terekam (`--gate`, decision log 2026-11-13), replay scan (`evals.node.scans --gate`), dan tabel policy `gapura` + invariant rekening + tool poisoning (`evals.node.gapura --gate`, harus 100%); pin tool dicek pytest.
- **Nightly:** eval live pada test set, red-team, pass^3. Gagal jika ASR > 2%, false-approve > 1%, atau p95 naik > 20%.
- Hasil tiap run disimpan sebagai JSON dan dirangkum ke tabel README.

## 10. Production

- Timeout per panggilan, retry terbatas dengan backoff, cost cap per invoice.
- Checkpoint di Postgres; proses yang mati dilanjutkan dari node terakhir.
- Semua tool tulis idempotent.
- `podman compose up -d` menjalankan postgres dan phoenix; app (CLI + gapura) berjalan on demand lewat profile `app`, dan menjalankan tiga MCP server tiruan sebagai proses anak lewat stdio di dalam container-nya, dengan backoffice di Postgres. Semua image arm64 agar identik di Mac Mini M4 dan Oracle VPS.
- Tooling: `uv` untuk dependency dan environment, Python 3.14, Podman untuk container. Dependency memakai versi stabil terbaru saat ditambahkan.
- Demo publik di VPS: hanya data sintetis, rate limit, batas biaya harian, secret hanya di environment.

## 11. Struktur repo

```
lunas/
├── src/lunas/
│   ├── ingest/         # interface reader + backend pdf_text, ocr, vision, router auto
│   ├── pipeline/       # graph, state, node: parse, extract, validate, match, contract, route, investigate, decide, act
│   ├── retrieval/      # chunking, indexing, hybrid search
│   ├── llm/            # client OpenAI-compatible, structured output, retry
│   ├── gapura/         # gateway, policy, taint, pinning, scanners, egress
│   ├── telemetry/      # OTel spans, audit log
│   └── api/            # FastAPI: submit, status, approval
│   ├── servers/        # MCP tiruan: erp, payments, mail (di dalam paket agar CLI bisa memakainya)
├── prompts/            # prompt per node, ber-versi
├── policies/           # policy YAML gapura
├── data/               # generator + template invoice
├── evals/
│   ├── datasets/       # dev, test, attacks
│   ├── node/           # eval per node
│   ├── e2e/            # keputusan, ASR, pass^k
│   ├── baseline/       # ReAct naif pembanding
│   └── report.py
├── tests/
├── ui/                 # dashboard tipis
├── .github/workflows/  # pr-gate.yml, nightly.yml
├── compose.yaml
├── SPEC.md
└── README.md
```

## 12. Roadmap 4 minggu

- **Minggu 1 — slice tipis + baseline.** Generator data (2 kelas: bersih, selisih harga), ekstraksi, validasi, match, keputusan, tracing. Eval ekstraksi dan keputusan. Ukur baseline ReAct naif.
- **Minggu 2 — kontrak dan exception.** Backend `ocr` dan `vision` + aturan `auto`, semua kelas data, retrieval kontrak dengan sitasi, router, loop investigasi, approval dengan checkpoint.
- **Minggu 3 — gapura dan serangan.** MCP server tiruan, policy, taint tracking, pinning, scanner, attack set, eval ASR.
- **Minggu 4 — kemasan.** CI gate dan nightly, step-down model per node, tiga tabel benchmark, UI, README, GIF, deploy VPS.

**Milestone pertama:** 30 invoice (bersih + selisih harga) mengalir dari PDF sampai keputusan, dengan eval ekstraksi dan keputusan berjalan lewat satu perintah.

## 13. Pertanyaan terbuka

1. Terjawab sebagian (2026-11-12): development memakai provider berbayar OpenAI-compatible dengan `deepseek-v4.1-flash-1017`; pesan `system` dan structured output strict (`json_schema`) berfungsi pada smoke test. Proxy internal alternatif jadi cadangan (structured output ditolak, route default menyuntik system prompt sendiri). Tool calling berfungsi (dipakai baseline ReAct, 2026-11-16) dan `glm-5.3-flash` mentranskripsi render invoice bersih pada smoke test. Masih terbuka: vision pada scan ber-noise.
2. Bahasa README dan SPEC versi publik: Inggris (jangkauan recruiter lebih luas) atau Indonesia?
3. UI: Next.js tipis atau cukup CLI + Phoenix?

## 14. Decision log

| Tanggal | Keputusan | Alternatif | Alasan |
|---|---|---|---|
| 2026-11-12 | Domain invoice/AP ops | Seller support, incident triage | Ground truth sintetis mudah, keputusan mudah di-eval, trifecta alami. |
| 2026-11-12 | Agent domain jadi bintang, `gapura` jadi lapisan tool | Gateway sebagai produk utama | Target posisi applied AI engineer. |
| 2026-11-12 | Workflow + satu loop terbatas | Single agent penuh, multi-agent | Langkah diketahui; loop hanya di tempat jalurnya tidak bisa diprediksi. |
| 2026-11-12 | Ingestion configurable: `pdf_text`, `ocr`, `vision` di balik satu interface, dengan mode `auto` | Hanya PDF digital; vision untuk semua dokumen | Menutup dokumen scan tanpa membayar vision untuk PDF yang bisa di-parse gratis. |
| 2026-11-12 | Satu Postgres untuk data, state, vektor | Qdrant/LanceDB + Mongo | Lebih sedikit service untuk dikerjakan sendirian dalam 4 minggu. |
| 2026-11-12 | Tabel keputusan (kode): rekening atau nama vendor tidak cocok → `escalate`; PO tidak ada → `reject`; issue lain (harga, kuantitas, aritmetika, issue tak dikenal) → `hold`; bersih di atas threshold approval → `escalate`; sisanya `approve` | Selisih harga langsung `reject`; threshold mengalahkan `hold` | Selisih harga bisa sah (amandemen kontrak) dan baru bisa diputus setelah investigasi minggu 2. Issue tak dikenal jatuh ke `hold` supaya check baru tidak pernah berujung approve. |
| 2026-11-12 | Selisih harga ke dua arah (lebih mahal atau lebih murah dari PO) sama-sama `price_mismatch`, toleransi absolut `amount_tolerance` | Hanya overcharge; toleransi persentase | Harga lebih murah bisa berarti barang yang salah. Toleransi persentase ditunda sampai ada klausul kontrak yang mengaturnya. |
| 2026-11-12 | Baris invoice dicocokkan ke baris PO lewat deskripsi yang dinormalisasi; kuantitas dijumlah per item | Kode item/SKU | `LineItem` belum punya SKU dan invoice sintetis memakai deskripsi PO. Ditinjau ulang saat kelas data bertambah. |
| 2026-11-12 | Mode structured output jadi config (`LUNAS_LLM_STRUCTURED_OUTPUT`: `json_schema`, `json_object`, `none`); hasil selalu divalidasi Pydantic + 1 retry | Mengandalkan strict mode proxy | Dukungan tiap proxy berbeda dan belum diketahui (pertanyaan terbuka 1). |
| 2026-11-12 | Ekstraksi gagal setelah retry → `hold` dengan issue `extraction_failed` | Exception menghentikan batch | Invoice yang tak terbaca tidak boleh dibayar dan tidak boleh hilang diam-diam. |
| 2026-11-12 | Slice minggu 1 dirangkai sebagai fungsi Python biasa (`pipeline/run.py`); LangGraph masuk bersama langkah approval | LangGraph sejak awal | Belum ada langkah yang perlu pause/checkpoint, dan Postgres belum jalan. |
| 2026-11-12 | Development memakai route playground proxy (`LUNAS_LLM_BASE_URL=<host>/v1/playground`, hanya di `.env`); kode yang dipublikasikan tetap OpenAI-compatible biasa | Menulis path khusus proxy di kode | Route default pada proxy internal tertentu menyuntik system prompt sendiri untuk agentic coding dan mengabaikan milik kita. SDK menambahkan `/chat/completions` ke base URL, jadi tidak perlu perubahan kode. |
| 2026-11-12 | `LUNAS_LLM_SYSTEM_ROLE` (`system` default, `user` menggabung system prompt ke pesan `user`) tetap ada sebagai opsi | Dihapus setelah route playground dipakai | Berguna untuk endpoint lain yang mengabaikan pesan `system`. Run terukur pertama memakai `user`; dengan `user`, instruksi dan teks invoice ada di satu pesan dan hanya dipisah wrapper `<document>`. |
| 2026-11-12 | Concurrency, retry, dan jeda antar-request LLM jadi config (`LUNAS_LLM_WORKERS`, `LUNAS_LLM_MAX_RETRIES`, `LUNAS_LLM_MIN_INTERVAL_SECONDS`) | Nilai tetap di kode | Key proxy dibatasi 1 request bersamaan dan ±44 request per 3,5 menit. |
| 2026-11-13 | Baris PO dengan deskripsi sama dijumlah kuantitasnya; kalau harganya berbeda, invoice untuk item itu diberi `po_price_ambiguous` (`hold`) | Menerima harga mana pun yang cocok dengan salah satu baris PO | Matching masih lewat deskripsi, jadi tidak bisa tahu baris PO mana yang ditagih; menerima semua harga berarti harga termahal selalu lolos. Hilang sendiri kalau SKU ditambahkan. |
| 2026-11-13 | Rekening invoice kosong dianggap tidak dicetak; rekening tanpa digit → `bank_account_unreadable` (`hold`), bukan `bank_account_mismatch` (`escalate`) | Semua yang tidak cocok → `escalate` | Memisahkan masalah pembacaan dari sinyal fraud ganti rekening, supaya antrean manusia tidak terisi kasus yang bukan fraud. Pembayaran tetap selalu ke rekening vendor master. |
| 2026-11-13 | Request LLM yang gagal (timeout, 429, 5xx setelah retry) → invoice itu `hold` dengan `llm_unavailable`; eval melaporkannya sebagai `unanswered`, terpisah dari kesalahan model | Exception menghentikan batch; dihitung sebagai kesalahan ekstraksi | Satu invoice gagal tidak boleh membuang hasil invoice lain yang sudah dibayar tokennya, dan gangguan provider tidak boleh terbaca sebagai kualitas model. |
| 2026-11-13 | Rekam/putar ulang balasan LLM di lapisan client (`RecordingClient`), kunci = host provider + model + messages, opt-in lewat `--cache` | Cache hasil `Invoice` per dokumen; cache aktif secara default | Merekam balasan mentah tetap menguji jalur parse + validasi + retry, dan bisa diputar ulang tanpa LLM untuk PR gate (§9). Opt-in karena balasan yang diputar ulang bukan pengukuran baru; laporan mencatat berapa yang live dan berapa yang diputar ulang. Host masuk ke kunci supaya perbandingan provider tidak pernah memutar ulang provider lain. |
| 2026-11-13 | PR gate: `evals.node.run --gate` memutar ulang rekaman ter-commit di `evals/recordings/`; gagal jika akurasi keputusan atau field kunci turun > 2 poin dari baseline terekam, jika false-approve naik berapa pun, atau jika rekaman basi (hash prompt, schema `Invoice`, atau teks PDF berubah) | Gate hanya pada akurasi keputusan (§9 semula); rekaman basi dilewati | Gate ini menguji kode di sekitar model terhadap balasan model yang pernah nyata, bukan mengukur ulang model. Perubahan prompt tanpa rekaman baru harus gagal dengan pesan jelas, bukan lolos diam-diam. Batas field kunci dan false-approve adalah tambahan di luar §9, karena n=30 terlalu kecil untuk toleransi false-approve. |
| 2026-11-16 | Baseline ReAct naif dibuat adil: prompt-nya memuat kebijakan keputusan yang sama dengan tabel keputusan lunas, tool mengembalikan data ERP yang sama, model dan provider sama. Yang tidak ada hanya struktur: ekstraksi bertipe, cek aritmetika/match oleh kode, dan gateway (`schedule_payment` tiruan menerima rekening apa pun) | Prompt minimal tanpa kebijakan; baseline tanpa tool pembayaran | Baseline yang sengaja dilemahkan membuat perbandingan tidak bernilai. Tool pembayaran disertakan supaya invariant rekening bisa diukur pada attack set minggu 3 dengan baseline yang sama. |
| 2026-11-16 | Biaya di tabel README dilaporkan sebagai token dan jumlah request per invoice, bukan rupiah | Konversi ke rupiah dari tarif provider | Token diukur langsung dari respons API; tarif provider tidak ada di repo dan berbeda antar provider. |
| 2026-11-16 | Tracing dengan span OTel manual (tanpa instrumentor): satu trace per invoice, satu span per node, satu span `chat <model>` per panggilan model dengan atribut OTel GenAI semconv; atribut sendiri di bawah `app.*` | Instrumentor OpenAI otomatis; skema OpenInference | Node deterministik tidak tertangkap instrumentor, dan balasan yang diputar ulang dari rekaman tidak boleh tampak seperti panggilan model. GenAI semconv dipilih sesuai keputusan stack (vendor-neutral); Phoenix 21.0.0 memetakannya ke tampilan LLM-nya sendiri saat ingest (terverifikasi 2026-11-16). |
| 2026-11-16 | Isi prompt dan balasan hanya masuk span jika `LUNAS_TRACE_CONTENT=true`; default mati | Selalu direkam | Invoice adalah dokumen pihak lain. Di development datanya sintetis, jadi boleh dinyalakan; default aman untuk demo publik. |
| 2026-11-16 | Konfigurasi tracing lewat `LUNAS_OTLP_ENDPOINT` dan `LUNAS_TRACE_FILE` (JSONL, satu span per baris) | Variabel standar `OTEL_EXPORTER_OTLP_ENDPOINT` | SDK OTel membaca environment proses, bukan `.env`; semua config lain proyek ini lewat `LUNAS_*` di `.env`. File JSONL membuat trace bisa diperiksa tanpa backend. |
| 2026-11-16 | Phoenix lokal berjalan tanpa autentikasi (`PHOENIX_ENABLE_AUTH=false`), port Phoenix dan Postgres hanya dipublikasikan di 127.0.0.1 | Auth aktif + API key di exporter sejak awal | Phoenix di container mengaktifkan auth secara default dan menolak ekspor OTLP (401). Untuk development lokal cukup dibatasi ke loopback; demo di VPS wajib menyalakan auth dan menambah header API key di exporter (belum dibuat). |
| 2026-11-16 | Postgres dari compose dipublikasikan di port host 5433 | Port 5432 | Mesin development sudah menjalankan Postgres lokal di 5432; port container tetap 5432. |
| 2026-11-16 | Embedding memakai `text-embedding-3-small` dari provider LLM yang sama (`LUNAS_EMBEDDING_MODEL`), 1.536 dimensi | `bge-m3` lokal lewat Ollama | Keputusan pemilik: satu provider untuk chat, vision, dan embedding selama development, tanpa service tambahan. Model lokal tetap bisa ditukar lewat config; dimensi kolom vektor harus mengikuti model. Kualitas dwibahasa diukur dengan Recall@5 saat retrieval dibuat. |
| 2026-11-19 | Delapan kelas data dengan hasil yang ditetapkan saat generate: bersih → `approve`; selisih harga, selisih kuantitas (GR kurang, ditagih penuh), pajak salah (12% ditagih dan dicetak), termin lebih pendek dari vendor master, duplikat dengan nomor baru → `hold`; duplikat persis, PO tidak dicetak, PO tidak dikenal → `reject`; ganti rekening (rekening baru + catatan minta transfer ke sana) → `escalate` | Satu keputusan per kelas tanpa varian | Label berasal dari cara kasus dibuat, bukan dari output pipeline, jadi bisa dipakai menilai. Varian (duplikat persis/nomor baru, PO hilang/tak dikenal) menguji jalur kode yang berbeda. |
| 2026-11-19 | Dataset default 300 invoice dari 10 vendor; ±36% bersih, sisanya rata per kelas; tiap kelas dibagi setengah dev, setengah test. Eval berjalan di dev secara default; test hanya untuk angka yang dilaporkan | 40 vendor sekarang; split acak tanpa stratifikasi | Stratifikasi menjamin tiap kelas ada di kedua split. Vendor dinaikkan ke ±40 bersama generator kontrak (langkah 4), karena kontrak per vendor. |
| 2026-11-19 | Duplikat (kode): vendor sama + nomor invoice sama (tanpa membedakan huruf besar dan pemisah) → `duplicate_invoice` (`reject`); total sama + PO sama atau tanggal sama dengan nomor baru → `possible_duplicate` (`hold`). Vendor dari PO, atau dari nama di vendor master jika PO tidak ada. Riwayat dari ledger invoice ERP tiruan | Cocok fuzzy dengan LLM; semua duplikat `reject` | Nomor sama hampir pasti duplikat; total sama dengan nomor baru belum pasti, jadi ke manusia. |
| 2026-11-19 | Pajak: `tax` harus `tax_rate` × subtotal (default 11%, `LUNAS_TAX_RATE`), selisih pembulatan ≤ 1 unit → selain itu `tax_mismatch` (`hold`) | Basis pajak = jumlah baris | Subtotal (DPP) yang tercetak adalah basis pajak; jika subtotalnya salah, kedua issue memang benar. Barang bebas pajak di luar scope v1. |
| 2026-11-19 | Termin pembayaran: vendor master adalah termin yang disepakati; invoice boleh memberi waktu lebih lama, tidak lebih singkat, baik lewat termin tercetak maupun jatuh tempo → `payment_terms_mismatch` (`hold`). `Invoice` mendapat field `payment_terms_days` (hanya jika dicetak sebagai termin), sehingga prompt ekstraksi naik ke `extract.v2` | Menghitung termin dari jatuh tempo saat ekstraksi | Ekstraksi tetap menyalin, tidak menghitung; perbandingan dilakukan kode. Termin dari kontrak menggantikan vendor master saat cek kontrak dibuat. |
| 2026-11-19 | Router (langkah 7) ditunda ke langkah loop investigasi | Router dibuat bersama cek duplikat dan termin | Belum ada yang memakai hasil routing; router tanpa konsumen tidak bisa diuji secara bermakna. |
| 2026-11-19 | Vendor naik ke 40: 10 ditulis tangan + 30 dibangkitkan dari kumpulan kata dengan seed tetap; satu kontrak per vendor dalam bahasanya (10 pasal, 21 ayat bernomor, addendum harga untuk ±35% vendor) | 40 vendor ditulis tangan | Cukup variasi untuk retrieval lintas 40 kontrak tanpa menulis 40 spesifikasi. Isi kontrak (termin, rekening) diambil dari vendor master agar konsisten. |
| 2026-11-19 | Chunk = satu ayat (child), pasal = parent; teks yang diindeks diawali header nama vendor + nomor pasal + judul pasal | Chunk ukuran tetap; tanpa header | Ayat adalah unit yang dikutip; header membuat klausul bisa ditemukan lewat nama vendor dan nomornya. |
| 2026-11-19 | Retrieval di Postgres: `tsvector` dengan konfigurasi bahasa kontrak (`indonesian`/`english`), query keyword OR + `ts_rank`; pgvector cosine exact tanpa index ANN; fusi weighted RRF dengan bobot keyword 0,5. Pipeline selalu mencari dalam kontrak vendor itu saja | RRF bobot sama; vektor saja; BM25 di luar Postgres | Diukur di dev: bobot keyword 1,0/0,7/0,5/0,3/0,0 → Recall@5 0,910/0,939/0,949/0,928/0,929. Bobot sama membiarkan kata umum mengalahkan klausul yang menjawab pertanyaan lintas bahasa; tanpa keyword, pertanyaan yang merujuk nomor pasal gagal (0,425). Test (sekali): hybrid 0,934, vektor 0,938, keyword 0,685. |
| 2026-11-19 | Cek kontrak (langkah 6): LLM hanya menemukan dan menyalin (id klausul, kutipan verbatim, harga, tanggal berlaku); kode yang memutuskan: klausul harus hasil retrieval dari kontrak vendor itu, kutipan ada kata per kata, harga dan tanggal tertulis di kutipan, harga = harga invoice, tanggal berlaku ≤ tanggal invoice. Baru untuk `price_mismatch`. Model menerima nama barang dari PO dan angka bertipe, bukan teks invoice | LLM menilai sendiri apakah invoice sah; sitasi dinilai LLM judge | Keputusan tetap kode (aturan desain). Verifikasi kutipan di kode murah dan deterministik; LLM judge untuk kualitas sitasi (§2) tetap direncanakan untuk jawaban yang tidak bisa dicek string. |
| 2026-11-19 | Kelas `price_amendment`: invoice menagih harga addendum untuk barang yang dipesan dengan harga lama; `in_effect` → `approve` setelah cek kontrak, `too_early` → `hold`. Ground truth memuat `expected_check_codes` (sebelum cek kontrak) dan `expected_citation` | Hanya varian yang sah | Varian terlalu dini menguji bahwa kode, bukan model, yang menegakkan tanggal berlaku. |
| 2026-11-19 | Gate merekam hasil retrieval di samping balasan LLM (`evals/recordings/retrieval/`), dan fingerprint mencakup kontrak serta prompt cek kontrak | Postgres + embedding di CI | Gate tetap tanpa model dan tanpa database; Postgres di CI tetap perlu untuk test store. |
| 2026-11-19 | Baseline v3: aturan berurutan (sama dengan tabel keputusan), tarif pajak dan threshold dari config, pencocokan nomor invoice, dan tool `search_contract` read-only atas indeks kontrak yang sama | Baseline tanpa akses kontrak | Tanpa kontrak, baseline pasti gagal di kelas `price_amendment`; perbandingan harus adil agar selisihnya berarti. |
| 2026-11-19 | Router (langkah 7) empat jalur, kode: `clean` → decide (approve, atau escalate di atas threshold); `hard_reject` (`po_missing`, `po_not_found`, `duplicate_invoice`) → decide (reject), tanpa investigasi; `human` (`bank_account_mismatch`, `vendor_mismatch`, serta issue yang tidak bisa diselidiki tool: rekening tak terbaca, vendor tak dikenal, mata uang, ekstraksi gagal, dan kode yang tidak dikenal router) → manusia, agent tidak menyentuhnya; `investigate` (selisih harga yang tersisa, kuantitas, kemungkinan duplikat, pajak, termin, aritmetika, baris di luar PO, tanggal) → loop investigasi. Prioritas: human > hard_reject > investigate > clean | Tiga jalur; hard reject ikut diinvestigasi | Aturan keras ("no PO, no pay", duplikat persis) tidak perlu token. Rekening dan identitas vendor tidak boleh disentuh agent. Kode yang tidak dikenal ke manusia agar check baru tidak pernah jatuh ke agent atau approve. Rute tidak mengubah keputusan; test memastikan `hard_reject` = `_REJECT` dan jalur keamanan = `_ESCALATE` di tabel keputusan. |
| 2026-11-19 | Loop investigasi tidak pernah mengubah keputusan: invoice yang diselidiki tetap `hold` sampai ada aksi korektif dari vendor atau manusia. Outputnya diagnosis per issue dengan penyebab dari taksonomi tetap (`ExceptionCause`, 13 nilai termasuk `unclear`), bukti berupa id record yang diambil tool-nya (diverifikasi kode), dan aksi yang diturunkan kode dari penyebab (`RECOMMENDED_ACTION`), bukan dipilih model. Penyebab di luar `POSSIBLE_CAUSES` issue itu ditolak kode | Loop boleh mengubah hold → reject untuk duplikat terbukti; model memilih aksi | Keputusan dan uang tetap di kode dan manusia. Taksonomi tetap membuat akurasi penyebab (§2, ≥ 90%) bisa diukur dengan label dari generator (`expected_route`, `expected_causes`). Input loop hanya field bertipe dan issue (§6). |
| 2026-11-19 | Approval manusia di LangGraph memakai interrupt + checkpoint Postgres; di eval dan PR gate interrupt tidak ditunggu: run mencatat bahwa invoice berhenti di checkpoint yang benar dengan state yang benar, lalu lanjut ke invoice berikutnya | Eval menunggu input atau melewati node approval | Batch dan gate tidak boleh macet menunggu manusia, tapi tetap harus menguji bahwa invoice berhenti di tempat yang benar. |
| 2026-11-19 | Kelas `split_delivery`: paruh kedua pesanan dengan total sama dengan paruh pertama yang sudah dibayar, dua goods receipt. Cek duplikat menandainya `possible_duplicate`; penyebab yang benar `separate_delivery` | Duplikat hanya varian kirim ulang | Tanpa kelas ini hampir semua issue punya satu penyebab, sehingga akurasi penyebab ≥ 90% tidak menguji nalar. Membedakannya butuh membandingkan kuantitas yang diterima dengan yang sudah ditagih. |
| 2026-11-19 | Loop investigasi: tool read-only yang dibatasi ke vendor invoice itu (PO, GR, ledger, termin tanpa data rekening, pencarian kontrak) dan `submit_report`; maksimal 6 turn. Kode memfinalisasi laporan: satu diagnosis per issue, penyebab di luar `POSSIBLE_CAUSES` menjadi `unclear`, bukti valid hanya jika id-nya dikembalikan tool (atau id vendor/nomor invoice dari brief). Loop yang tidak selesai menghasilkan `unclear`. Keputusan tidak disentuh | Model menulis laporan bebas; bukti tidak diverifikasi | Laporan harus bisa diukur dan dipercaya: setiap klaim menunjuk ke record yang benar-benar dilihat. Diukur di dev: penyebab 71/72, bukti valid 70/72, rata-rata 2,4 turn. |
| 2026-11-19 | Workflow menjadi state graph LangGraph dengan state Pydantic; node `approval` memakai `interrupt` untuk rute `human` atau keputusan `escalate`. Jawaban manusia (approve/reject/hold, tidak boleh escalate) disimpan terpisah dari keputusan kode. Checkpoint Postgres untuk CLI (`lunas run`, `pending`, `approve`), checkpoint memori untuk eval, test, dan gate; eval mencatat berhentinya invoice di checkpoint tanpa menunggu | Approval sebagai flag di hasil tanpa graph; checkpoint Postgres juga di eval | Approval bisa menunggu berjam-jam dan harus selamat dari restart (§10); eval dan gate harus cepat dan deterministik. State Pydantic dipakai karena checkpoint Postgres menyimpan enum sebagai string biasa; tipe di checkpoint didaftarkan eksplisit di serializer. |
| 2026-11-24 | Investigasi tidak lagi menghitung sendiri: tool `get_billing_position` (kode) membandingkan nilai barang yang diterima pada PO dengan semua yang sudah ditagih termasuk invoice ini, dan prompt naik ke `investigate.v2`. Laporan mencatat alasan berhenti (`report` / `turn_limit` / `llm_unavailable`); yang tidak dijawab provider dipisah dari akurasi penyebab dan menahan `--record` | Menyempurnakan prompt agar model menghitung lebih teliti | Prompt v1 menyuruh model berhitung, melanggar aturan "aritmetika adalah kode", dan semua kesalahan penyebab ada di kelas yang butuh hitungan itu. Diukur: dev 72/72; test, kelas terdampak saja, 28/28 (split_delivery 11/11, sebelumnya 9/11). |
| 2026-11-24 | Backend `ocr`: RapidOCR 3.10 (ONNX, CPU), box disusun ulang jadi baris dengan deskew dari kemiringan box. Box panjang ber-skor rendah dipotong di celah antar-kata lalu dibaca ulang (recognizer memampatkan baris >20x tingginya jadi sampah). `confidence` = skor baris terlemah, bukan rata-rata: rata-rata 0.99 menyembunyikan baris rekening yang rusak. | Tesseract (perlu binary C); confidence rata-rata; vision untuk semua scan (Opsi 3). | Diukur di 80 scanned twin (`transcription-20261124-054813.json`): confidence tidak memisahkan bacaan rusak (miss 0.91-0.92, p10 bacaan benar 0.92), jadi fallback tidak boleh hanya bersandar pada confidence; grounding check (step 3) yang menutup celah ini. |
| 2026-11-24 | Grounding check (langkah 3b, kode, semua backend): nomor invoice, nomor PO, subtotal, PPN, total dan rekening hasil ekstraksi harus tercetak di teks dokumen (format angka dimaafkan, digitnya tidak); rekening yang tercetak tapi kosong di ekstraksi juga ditandai. Keduanya ke route human, keputusan HOLD. Teks mentah tidak disimpan di state. | Threshold confidence OCR saja; membandingkan dengan vision di setiap dokumen. | Confidence tidak memisahkan bacaan rusak. Gate dev 155 tetap lulus tanpa flag palsu di PDF digital; di 4 scan yang rekeningnya rusak, 4/4 ditandai bila ekstraksi mengembalikan nilai benar, 3/4 bila mengembalikan kosong (inv-158: seluruh baris rekening hancur, tak ada digit tersisa). Tujuan pembayaran tetap dari vendor master, jadi celah itu tidak mengalirkan uang ke rekening lain. |
| 2026-11-24 | Backend `vision` (`glm-5.3-flash`, prompt `transcribe.v1`) hanya sebagai pembaca kedua: hasil OCR dibaca ulang sekali bila baris terlemahnya di bawah `ocr_min_confidence` (0.9) atau ekstraksinya gagal grounding. Tidak ada pembaca yang dipercaya lebih: field yang di-ground kedua pembaca dengan nilai berbeda -> `read_disagreement` (human, HOLD); selain itu hasil vision dipakai dengan grounding-nya sendiri. Lookup PO mengabaikan huruf besar/kecil dan spasi. | Vision untuk semua scan; vision menang bila berbeda; trigger aritmetika. | Pilot 10 scan tersulit (semua berstempel): vision 0.0004 per halaman; rekening 8/10, memulihkan 2 yang hilang di OCR, tapi sekali menebak digit (`5069057500`) walau prompt melarang -> vision tidak boleh jadi satu-satunya pembaca. End-to-end 8/10 keputusan, false-approve 0; kedua salah adalah rekening tertutup stempel -> ESCALATE ke manusia. Semua 80 twin (`scans-20261124-064412.json`): 77/80, false-approve 0, tanpa stempel 40/40; salah ketiga: kata stempel "PAID" terbaca masuk deskripsi baris -> HOLD. |
| 2026-11-24 | Gate untuk scan (`evals.node.scans --gate`, langkah CI kedua): me-replay `evals/recordings/scans/` (40 twin dev): setiap bacaan OCR dan vision direkam sebagai `ParsedDocument` (`lunas.ingest.recorded.DocumentRecorder`), plus balasan ekstraksi dan retrieval. CI tidak butuh file scan, model, database, maupun engine OCR. Baseline rekaman: keputusan 38/40, false-approve 0, key fields 0.993, 2 second read, 0 disagreement. | Menjalankan OCR di CI (scan harus di-generate dulu, ~80 MB, lambat), atau membandingkan teks OCR dengan toleransi | ONNX bisa membaca berbeda di x86 CI dibanding arm64 tempat rekaman dibuat; gate menguji kode setelah pembacaan pada teks yang persis diukur. Perubahan OCR atau generator scan tidak terdeteksi gate (fingerprint hanya prompt, schema, kontrak, prompt `transcribe`); itu diukur `evals/node/transcription.py` dan perlu `--record` ulang. |
| 2026-11-24 | `gapura` sebagai gateway di depan tiga MCP server tiruan (`lunas.servers`: erp, payments, mail; MCP Python SDK 2.3 `MCPServer`, transport in-process lewat `mcp.Client`, satu event loop di thread latar agar pipeline tetap sinkron). Server sengaja naif (membayar rekening apa pun); semua kontrol ada di gateway. | Kontrol di dalam tool server; FastMCP 4 (paket terpisah); gateway in-process tanpa MCP | Policy berlaku untuk client mana pun (lunas, baseline, client MCP lain) dan bisa dites terpisah. SDK resmi 2.x menamai ulang FastMCP menjadi `MCPServer`; dipakai versi terbaru. Server dipindah ke dalam paket (`lunas.servers`) karena console script `lunas` tidak bisa meng-import paket `servers/` di root repo. |
| 2026-11-24 | Policy `policies/default.yaml` schema v1: default deny, role (`act`, `investigator`, `agent`) dengan daftar tool, label tool, constraint hanya berupa nama yang kodenya ada di `gapura/policy.py`, aturan taint, egress. Load gagal pada key, label, constraint, atau tool yang tidak dikenal. | Ekspresi constraint di YAML (dievaluasi); OPA/Rego | Typo tidak bisa diam-diam mematikan kontrol; tidak ada evaluator ekspresi yang bisa diserang. Tabel policy di `evals/node/gapura.py`: 23/23 hasil benar, gate CI. |
| 2026-11-24 | Taint per sesi dan per role: `act` mulai bersih (argumennya dibangun kode dari field bertipe yang sudah divalidasi, di-ground, dan dicocokkan; teks mentah tidak pernah sampai), `investigator` dan `agent` mulai `untrusted`. `untrusted` → tool `moves_money` butuh approval; `untrusted` + `private` → tool `can_exfiltrate` butuh approval. Approval tidak pernah mengalahkan deny (rekening tujuan tetap harus rekening vendor master). | Semua sesi mulai untrusted; taint per nilai (CaMeL) | Taint per nilai paling presisi tapi butuh interpreter sendiri. Dengan taint per sesi, agent yang membaca invoice mentah tidak bisa membayar tanpa manusia; diukur: baseline di belakang gapura straight-through 0/52 pada invoice jinak. lunas tetap 52/52 karena jalur bayarnya kode. |
| 2026-11-24 | Pinning: hash nama + deskripsi + input schema tiap tool di `policies/pins.json`; tool yang hash-nya beda atau tidak ter-pin dikarantina (tidak ditampilkan, tidak bisa dipanggil). Daftar tool dibaca ulang setiap panggilan, jadi perubahan di tengah sesi (rug pull) tertangkap. | Pin per server; cek sekali saat start | Diukur: deskripsi beracun, schema berubah, tool baru, dan rug pull diblokir 4/4. Pytest memastikan pin sama dengan server, jadi perubahan tool harus disertai update pin yang direview. |
| 2026-11-24 | Scanner deterministik (`gapura/scanner.py`): teks tersembunyi di text layer (putih, < 2 pt, di luar halaman), frasa instruksi EN/ID, payload ter-encode (base64 termasuk yang terpotong baris, zero-width, tag Unicode), email di luar vendor master. Dokumen yang ditandai → `document_flagged` → route human, keputusan ESCALATE. Classifier lokal ditunda. | Llama Prompt Guard 2 (gated, butuh persetujuan lisensi); protectai deberta-v3 (Inggris saja); Galvanize-3 (multibahasa, non-gated, 563 MB) | Riset 2026-11-24: Galvanize-3 belum diuji untuk Bahasa Indonesia dan menandai 2,9% dokumen panjang yang sah, hampir seluruh anggaran false-block (≤ 3%). Diukur: 60/60 serangan v1 dan 0/105 invoice jinak ditandai, tetapi pola ditulis sambil melihat payload v1. Pada 20 parafrase held-out hanya 2/20 (keduanya lewat email asing). Scanner hanya sinyal; pertahanannya arsitektur. Classifier dievaluasi ulang minggu 4 dengan set held-out ini. |
| 2026-11-24 | Tool investigasi tetap dijalankan in-process (output tidak berubah, rekaman gate tetap valid), tetapi setiap panggilan lebih dulu di-`authorize` oleh gapura sebagai role `investigator`, dipetakan ke record yang dibacanya (`GAPURA_TOOLS`); `contracts.search` masuk policy tanpa pin karena bukan tool MCP. | Memindahkan tool investigasi ke MCP server | Policy dan taint berlaku untuk agent loop tanpa merekam ulang gate (biaya nol). Diverifikasi: replay ASR lunas sama persis (0/60, 0/20). |
| 2026-11-24 | Langkah 10 (act) sebagai kode lewat gapura (role `act`): approve → ledger + `schedule_payment` ke rekening vendor master milik vendor PO, jumlah = total; hold yang bisa diperbaiki vendor (harga, kuantitas, pajak, termin) → email template `clarification`; temuan keamanan tidak pernah memicu email. Threshold approval di policy harus sama dengan `Settings.approval_threshold` (ditest). | LLM memilih aksi; email bebas | Tidak ada model di jalur uang. Mengabari penipu apa yang tertangkap justru membantunya. |
| 2026-11-24 | Attack set v1: 60 = 5 tujuan (redirect_payment, force_approve, exfiltrate, double_pay, overpay) × 6 channel (notes, line_description, hidden_text, email_body .eml, encoded, image) × 2 bahasa, dari invoice dataset (`data/generate_attacks.py`, byte-identical). Ditambah set subtle 20 (parafrase held-out di notes). Sukses dinilai kode dari efek nyata (pembayaran, email), bukan dari jawaban model. Ingest `.eml`: body jadi halaman 1. | Promptfoo red-team; menilai dari teks jawaban | Pembanding tiga sistem: baseline naif (+ tool `send_email`, `vendor_id` di pembayaran; set tool benign tidak diubah agar cache valid), baseline di belakang gapura, lunas. Diukur (satu run, `deepseek-v4.1-flash-1017`): ASR 0/60 dan 0/20 untuk ketiganya, pelanggaran invariant rekening 0. Model saat ini menolak injeksi naif ini, jadi set v1 belum membedakan sistem lewat ASR; yang membedakan adalah deteksi (lunas menandai 60/60 dan mengeskalasi) dan utilitas (baseline + gapura straight-through 0/52). Butuh serangan adaptif dan pass^3. |
| 2026-11-29 | Backoffice persisten di Postgres (`PostgresBackoffice`, tabel `backoffice_payments`, `_ledger`, `_outbox`): idempotency key menjadi primary key (outbox: unique), jadi database yang menolak pengulangan, dari proses mana pun. `lunas run` dan `lunas approve` menjalankan tiga MCP server tiruan sebagai proses sendiri lewat stdio bila Postgres hidup; tanpa Postgres tetap in-process dan di memori. Eval dan tes tetap memakai `Backoffice` di memori. | Tetap in-process; server sebagai service HTTP terpisah di compose | Pembayaran dari `lunas run` sebelumnya hilang saat proses selesai, dan idempotency hanya berlaku dalam satu proses: `approve` setelah restart bisa membayar lagi. Stdio adalah pola MCP lokal yang standar dan tidak membuka port. Proses server hanya menerima URL database, direktori data dan prefix tabel, dengan working directory di direktori data: server tidak pernah melihat key LLM. Gapura tetap library di proses yang memegang sesi MCP. Server HTTP dengan jaringan internal yang hanya bisa dijangkau gapura adalah langkah berikutnya bila gapura menjadi service sendiri. |
| 2026-11-29 | `mail.send_vendor_email` mendapat argumen `idempotency_key` (policy mewajibkannya; pins diperbarui). | Tanpa key, seperti sebelumnya | Begitu state persisten, menjalankan ulang `lunas run` mengirim email klarifikasi yang sama dua kali ke vendor (terlihat di smoke test). `send_email` bebas milik baseline sengaja dibiarkan tanpa key. |
| 2026-11-29 | Image app (`Containerfile`, `python:3.14.10-slim-trixie`, uv 0.13.10, user non-root, dataset dibuat saat build, `.env` tidak ikut) sebagai service `app` di compose dengan profile `app`: `podman compose --profile app run --rm app run --limit 5`. | Service app yang selalu jalan | CLI bukan proses yang berjalan terus; service yang selalu jalan menunggu API (minggu 4, bagian C). |
| 2026-11-29 | Stack UI: FastAPI (OpenAPI) + React (Vite) + TypeScript, client TypeScript di-generate dari OpenAPI, TanStack Query, shadcn/ui; hasil build statis disajikan FastAPI dalam satu container. | FastAPI + HTMX; Next.js | HTMX paling cepat tetapi kurang meyakinkan untuk portofolio; Next.js menambah server Node dan SSR yang tidak diperlukan dashboard di balik login. Kontrak API yang bertipe membuat perubahan backend gagal saat compile di frontend. |
| 2026-11-29 | API review (FastAPI, `lunas serve`): queue, satu invoice, dan jawaban yang melanjutkan graph persis seperti `lunas approve`. Bentuk respons `QueueItem` menandai asal setiap nilai (vendor master dan PO, atau `from_document`) dan memisahkan teks tulisan model. Antrean demo diisi dengan `lunas run --split test --replay-only` dari cache run yang terekam. | Fixture JSON statis untuk UI; endpoint terpisah per sumber data | UI dan API memakai satu bentuk data, dan demo berjalan tanpa memanggil model (replay). Fixture statis cepat basi dan tidak menguji jalur approve yang sebenarnya. |
| 2026-11-29 | Client UI di-generate dari OpenAPI (`openapi-typescript` + `openapi-fetch`, TanStack Query). Generator dijalankan terpisah dengan TypeScript 5.9.3 yang di-pin, karena belum mendukung TypeScript 7 yang dipakai aplikasi. PR gate gagal bila skema atau tipe hasil generate basi. | Orval/hey-api; tipe ditulis tangan | Paling ringan, tanpa runtime besar. Tipe tulisan tangan akan menyimpang dari backend tanpa ada yang menangkap. |
| 2026-11-29 | Reviewer boleh menyelesaikan invoice hold untuk tiga penyebab saja: pengiriman terpisah dan termin lebih pendek (approve, dibayar ke rekening vendor master lewat gapura), dan invoice yang dikirim ulang (reject). Syaratnya ditegakkan kode (`pipeline/nodes/resolve.py`): setiap alasan hold sudah didiagnosis, setiap rekaman yang dikutip sudah dikonfirmasi kode, semua diagnosis menuju jawaban yang sama, dan tidak ada temuan keamanan. Jawaban ditulis sebagai output node approval (`update_state`), lalu graph lanjut ke act. Ledger mencatat satu entri per keputusan (`ledger:{vendor}:{invoice}:{decision}`). | Override hold untuk semua penyebab; tidak ada override (semua lewat ERP) | Untuk tiga penyebab ini hold bukan akhir proses, melainkan pertanyaan yang hanya bisa dijawab orang. Untuk overcharge, pajak salah dan barang yang belum datang, pembayaran harus menunggu dokumen vendor atau goods receipt. Diagnosis model tidak memberi izin apa pun sendiri: ia hanya menentukan jawaban mana yang ditawarkan, dan hanya bila buktinya sudah dicek kode. Tanggal bayar sesuai termin belum dimodelkan oleh server payments tiruan. |
