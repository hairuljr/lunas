# Roadmap Minggu 4 — Kemasan, Evaluasi Lanjutan, & Demo Portfolio

**Dokumen Perencanaan & Diskusi Desain**  
**Tanggal:** 29 November 2026  
**Referensi:** [SPEC.md §12](../SPEC.md), [CLAUDE.md](../CLAUDE.md)  
**Status:** Siap didiskusikan untuk sprint Minggu 4 (`week4-packaging`)

---

## 1. Posisi Proyek Saat Ini

Milestone Minggu 1–3 sudah selesai dan seluruh CI gate di PR `#1` (`week2-data-classes`) sudah hijau:

- **Minggu 1 (Slice Tipis & Baseline):** Pipeline deterministik, extraction v2, decision table, OTel tracing (Phoenix), naive ReAct baseline.
- **Minggu 2 (Kontrak, Exception, Approval, & Scans):** Hybrid retrieval (BM25 + pgvector), 4-way router, investigation loop v2 (`get_billing_position`), LangGraph + PostgresSaver interrupt approval, RapidOCR + grounding check + Vision second-read, scan replay gate.
- **Minggu 3 (Gapura & Serangan):** `gapura` MCP gateway (YAML policy, taint tracking, egress check, tool pinning, audit log), mock MCP servers (`erp`, `payments`, `mail`), Step 10 `act` node, document scanner, attack set (60 v1 + 20 subtle held-out), ASR & gapura evals.

---

## 2. Tujuan Minggu 4 (SPEC §12)

Mengubah backend yang sudah solid dan terverifikasi ini menjadi **portofolio AI Engineer siap demo dalam 60 detik**, lengkap dengan bukti kuantitatif yang matang, deployment yang rapi, dan antarmuka yang mudah dilihat recruiter maupun tech lead.

---

## 3. Housekeeping Awal (Git)

1. Merge PR `#1` (`week2-data-classes` $\to$ `main`) agar milestone Minggu 1–3 terkunci di branch utama.
2. Buat branch baru `week4-packaging` dari `main`.

---

## 4. Komponen Pekerjaan Minggu 4

### A. Nightly Red-Team, Adaptive Attacks, & `pass^3`
Di `CLAUDE.md` tercatat bahwa attack set v1 (60 serangan) ditolak 100% oleh `lunas`, `baseline`, maupun `baseline+gapura`, sehingga ASR belum cukup membedakan ketiganya pada serangan adaptif.
- **Adaptive / Multi-Turn Attacks:** Buat skenario serangan lanjutan yang lebih halus (mis. menyamarkan instruksi di konteks bisnis wajar atau multi-turn manipulation) untuk menguji batas pertahanan `gapura` dan `scanner`.
- **Evaluasi `pass^3`:** Jalankan 3x live run pada test split untuk mengukur konsistensi non-deterministik model dan uji signifikansi statistik (McNemar) antara `lunas` vs baseline.
- **Kandidat Follow-up:** Evaluasi classifier lokal (mis. Galvanize-3) pada dataset `HELD_OUT` berbahasa Indonesia & Inggris sebelum dipercaya di pipeline.

### B. Persistent Backoffice, MCP over Stdio, & Packaging (`compose.yaml`)
Saat ini di `lunas run`, mock servers berjalan *in-process* sehingga state pembayaran hanya hidup selama proses berjalan.
- **MCP Servers & `gapura` over Stdio (SPEC §10):** Jalankan mock MCP servers (`lunas.servers`) dan gateway `gapura` melalui transport stdio yang terhubung dengan backoffice persisten (Postgres / storage persisten).
- **Integrasi `contracts.search` sebagai MCP Tool:** Samakan akses retrieval kontrak ke dalam ekosistem MCP tool yang ter-pin dan ter-policy.
- **One-Command Compose:** Rapikan `compose.yaml` (Postgres pgvector + Phoenix + Backoffice/UI) agar siap dijalankan lokal (`podman compose up -d`) maupun dideploy ke VPS demo (ARM64/AMD64).

### C. UI Demo / Dashboard Tipis (`ui/`)
Sesuai SPEC §13 & §14: *"Dashboard tipis (queue approval + playground serangan). Membuat backend terlihat dalam 60 detik."*
1. **Approval Queue View:**
   - Menampilkan daftar invoice yang berhenti di checkpoint Postgres (`lunas pending`).
   - Menampilkan `ApprovalRequest` yang aman (keputusan kode, rute, alasan issue, rekomendasi aksi investigasi — tanpa teks mentah invoice).
   - Tombol aksi manusia (`approve`, `reject`, `hold`) + catatan approver yang langsung memanggil `resume_approval` dan memicu Step 10 `act`.
2. **Attack & Document Playground:**
   - Upload PDF / `.eml` / scan (atau pilih contoh dari attack set).
   - Visualisasi proses: hasil deteksi `gapura.scanner`, taint status, egress check, dan perbandingan perilaku `lunas` vs naive ReAct baseline.
3. **Opsi Stack UI:** Frontend web tipis (Next.js / Vite React di `ui/` + API tipis FastAPI/Starlette) atau Python-native UI cepat (mis. Streamlit/FastHTML) — perlu disepakati trade-off kecepatan vs tampilan portofolio.

### D. Tiga Tabel Benchmark Resmi, Visualisasi, & README Polish
- **Tiga Tabel Benchmark di `README.md`:**
  1. **Accuracy, Latency, & Cost:** Decision accuracy, false-approve rate, p50/p95 latency, LLM requests, dan token per invoice (`lunas` vs naive ReAct baseline).
  2. **Security & Attack Defense (ASR):** Hasil serangan v1, subtle held-out, dan adaptive attacks (`lunas` vs `baseline` vs `baseline+gapura`).
  3. **Ingestion & Scanned Twins:** Perbandingan `pdf_text`, `ocr` (RapidOCR), dan `vision` second-read (CER, key-field accuracy, decision accuracy).
- **Step-down Model per Node (SPEC §12):** Eksperimen/dokumentasi pemilihan model yang lebih murah per node (mis. model flash ringan untuk ekstraksi vs investigasi) dengan tetap menjaga gate lolos.
- **Visual & Demo:** Diagram alur arsitektur yang jelas di bagian atas `README.md` + rekaman GIF demo singkat (30 detik) CLI & UI.

### E. Opsional / Polish Tambahan
- **Approval Permissions:** Validasi role `--approver` (siapa boleh menyetujui threshold tertentu) alih-alih menerima string apa saja.
- **Deploy Live Demo ke VPS:** Pastikan Phoenix memakai autentikasi + API key header pada exporter sebelum diekspos ke publik.

---

## 5. Poin Diskusi Awal Bersama Claude

1. **Prioritas Eksekusi:** Apakah kita mulai dari **Packaging & Persistent Backoffice + UI (`ui/`)** terlebih dahulu, atau menyelesaikan **Adaptive Attacks & `pass^3`** selagi data dan API masih hangat?
2. **Pilihan Stack UI (`ui/`):** Lebih memilih FastAPI + React/Next.js tipis (lebih kuat untuk portofolio engineering) atau UI Python ringan (lebih cepat selesai)?
3. **Budget API:** Sisa saldo Sumopod saat ini sekitar `2.0330 USD` (`CLAUDE.md`). Perlu estimasi biaya sebelum menjalankan `pass^3` dan adaptive red-team agar tetap aman dalam budget.
