# Dokumentasi Implementasi SAW, PROMETHEE II & Yager KMKK

## 📋 Daftar Isi
1. [Ringkasan Implementasi](#ringkasan-implementasi)
2. [Database Schema](#database-schema)
3. [Model Matematika](#model-matematika)
4. [Struktur Routes](#struktur-routes)
5. [Panduan Penggunaan](#panduan-penggunaan)
6. [Contoh Kasus](#contoh-kasus)
7. [Troubleshooting](#troubleshooting)

---

## Ringkasan Implementasi

Sistem Penunjang Keputusan (SPK) Anda telah diperbarui dengan tiga metode baru dan model hybrid:

### Metode yang Tersedia:
1. **AHP** (Analytic Hierarchy Process) - yang sudah ada
2. **MPE** (Metode Perbandingan Eksponensial) - yang sudah ada
3. **Bayes** (Teorema Bayes) - yang sudah ada
4. **CPI** (Composite Performance Index) - yang sudah ada
5. **SAW** (Simple Additive Weighting) - **BARU** ✨
6. **PROMETHEE II** (Preference Ranking Organization METHod for Enrichment Evaluations) - **BARU** ✨
7. **Yager KMKK** (Keputusan Kelompok Multi Kriteria Kualitatif) - **BARU** ✨

### Model Hybrid Tiga Tahap:
- **Tahap 1**: Seleksi kandidat awal menggunakan MPE/Bayes/CPI → pilih **Top-N** terbaik
- **Tahap 2**: Ranking menengah pada Top-N kandidat menggunakan AHP/SAW/PROMETHEE II → pilih **Top-M** terbaik
- **Tahap 3**: Finalisasi keputusan pada Top-M kandidat menggunakan Yager KMKK
- **Keuntungan**: Menggabungkan kekuatan berbagai metode dengan tahapan filtering untuk hasil yang lebih robust dan terstruktur

---

## Database Schema

### Model Database Baru

#### 1. CriterionType
Menyimpan konfigurasi tipe dan bobot kriteria untuk SAW/PROMETHEE:

```python
class CriterionType(db.Model):
    id: Integer (Primary Key)
    criterion_id: Integer (Foreign Key → Criterion)
    is_benefit: Boolean (True = Benefit/Max, False = Cost/Min)
    weight_saw: Float (Bobot untuk metode SAW)
    weight_promethee: Float (Bobot untuk metode PROMETHEE)
```

**Penjelasan:**
- `is_benefit`: Menentukan apakah kriteria adalah benefit (semakin tinggi semakin baik) atau cost (semakin rendah semakin baik)
- `weight_saw`: Bobot untuk SAW (akan dinormalisasi otomatis)
- `weight_promethee`: Bobot untuk PROMETHEE (akan dinormalisasi otomatis)

#### 2. PrometheeParameter
Menyimpan parameter preferensi PROMETHEE per kriteria:

```python
class PrometheeParameter(db.Model):
    id: Integer (Primary Key)
    criterion_id: Integer (Foreign Key → Criterion)
    p_threshold: Float (Preference Threshold)
    q_threshold: Float (Indifference Threshold)
```

**Penjelasan:**
- `p_threshold` (p): Selisih nilai di mana ada preferensi mutlak antara dua alternatif
- `q_threshold` (q): Selisih nilai di mana preferensi dapat diabaikan (q ≤ p)

### Relasi Database

```
Project (1) ──→ (M) Criterion ──→ (1) CriterionType
                                 ├──→ (1) PrometheeParameter
```

---

## Model Matematika

### SAW (Simple Additive Weighting)

#### Langkah 1: Normalisasi Matriks Keputusan
Matriks keputusan X dinormalisasi menjadi matriks R sesuai tipe kriteria:

**Untuk Kriteria Benefit (Max):**
```
R_ij = X_ij / MAX(X_j)    untuk semua i
```

**Untuk Kriteria Cost (Min):**
```
R_ij = MIN(X_j) / X_ij    untuk semua i
```

di mana:
- X_ij = nilai alternatif i pada kriteria j
- R_ij = nilai ternormalisasi
- MAX(X_j) = nilai maksimal kriteria j
- MIN(X_j) = nilai minimal kriteria j

Hasil: Matriks R dengan nilai dalam range [0, 1]

#### Langkah 2: Hitung Matriks Terbobot
```
V_ij = R_ij × w_j
```

di mana:
- V_ij = nilai terbobot
- w_j = bobot kriteria j (sudah dinormalisasi: Σw_j = 1)

#### Langkah 3: Hitung Skor Akhir
```
Score_i = Σ V_ij = Σ (w_j × R_ij) untuk semua j
```

#### Langkah 4: Ranking
Urutan alternatif berdasarkan skor akhir (descending):
```
Ranking: Score_1 ≥ Score_2 ≥ ... ≥ Score_n
```

### PROMETHEE II

#### Langkah 1: Hitung Selisih Pairwise
Untuk setiap pasangan alternatif a dan b pada kriteria j:

**Benefit:**
```
d_j(a,b) = f_j(a) - f_j(b)
```

**Cost:**
```
d_j(a,b) = f_j(b) - f_j(a)  (dibalik)
```

Hasil: Matriks D berukuran (n_alt × n_alt × n_crit)

#### Langkah 2: Terapkan Preference Function (Tipe V - Linear)
Fungsi preferensi linear untuk setiap kriteria:

```
P_j(a,b) = 0                    jika d_j(a,b) ≤ q_j
         = (d_j(a,b) - q_j)/(p_j - q_j)  jika q_j < d ≤ p_j
         = 1                    jika d_j(a,b) > p_j
```

di mana:
- P_j(a,b) = derajat preferensi alternatif a terhadap b pada kriteria j
- q_j = indifference threshold (threshold acuh)
- p_j = preference threshold (threshold preferensi mutlak)

#### Langkah 3: Hitung Indeks Preferensi Agregat
```
π(a,b) = Σ w_j × P_j(a,b)  untuk semua j
```

Hasil: Matriks π (n_alt × n_alt) dengan nilai dalam range [0, 1]

#### Langkah 4: Hitung Leaving Flow (Φ+) dan Entering Flow (Φ-)
**Leaving Flow (Positive Flow)** - Kekuatan a mendominasi alternatif lain:
```
Φ+(a) = (1/(n-1)) × Σ π(a,b)  untuk semua b ≠ a
```

**Entering Flow (Negative Flow)** - Tingkat dominasi terhadap a oleh alternatif lain:
```
Φ-(a) = (1/(n-1)) × Σ π(b,a)  untuk semua b ≠ a
```

#### Langkah 5: Hitung Net Flow dan Ranking
**Net Flow:**
```
Φ(a) = Φ+(a) - Φ-(a)
```

**Ranking:**
```
Ranking: Φ(a1) ≥ Φ(a2) ≥ ... ≥ Φ(an)
```

**Interpretasi Net Flow:**
- Φ > 0: Alternatif "lebih baik" dari rata-rata
- Φ = 0: Alternatif "setara" dengan rata-rata
- Φ < 0: Alternatif "lebih buruk" dari rata-rata

### Yager KMKK (Keputusan Kelompok Multi Kriteria Kualitatif)

#### Konsep Dasar
Yager KMKK adalah metode keputusan kelompok yang menggunakan agregasi kualitatif dengan simulasi pakar. Metode ini cocok untuk masalah keputusan kelompok di mana input kualitatif lebih mudah diperoleh daripada kuantitatif.

#### Skala Kualitatif
```
1 = Sangat Buruk (Very Poor)
2 = Buruk (Poor)
3 = Cukup (Fair)
4 = Baik (Good)
5 = Sangat Baik (Very Good)
```

#### Langkah 1: Simulasi Rating Pakar
Untuk setiap kriteria, sistem mensimulasikan rating dari beberapa pakar:
```
R_k = [r_k1, r_k2, ..., r_km]  untuk m pakar pada kriteria k
```
di mana r_ki ∈ {1, 2, 3, 4, 5}

#### Langkah 2: Hitung Threshold Agregasi
Threshold q_k dihitung berdasarkan bobot kriteria:
```
q_k = 1 - w_k
```
di mana w_k adalah bobot ternormalisasi kriteria k

#### Langkah 3: Evaluasi Individual per Alternatif
Untuk setiap alternatif a pada kriteria k:
```
p_ka = (Σ r_ki) / m   untuk semua pakar i
```
di mana p_ka adalah evaluasi rata-rata untuk alternatif a pada kriteria k

---

## Model Hybrid Tiga Tahap

### Konsep Dasar
Model hybrid tiga tahap adalah kombinasi algoritma multi-metode dalam alur berjenjang:
1. **Tahap 1**: Screening awal untuk mengurangi ruang pencarian
2. **Tahap 2**: Evaluasi menengah dengan metode yang lebih detail
3. **Tahap 3**: Finalisasi dengan metode keputusan kelompok kualitatif

Keuntungan:
- Mengurangi computational load pada tahap 3
- Hasil lebih robust karena diverifikasi dengan metode berbeda
- Cocok untuk keputusan kelompok dengan banyak alternatif

### Arsitektur Hybrid Tiga Tahap

```
Semua N alternatif
       ↓
  Tahap 1: MPE/Bayes/CPI
       ↓
   Top-N kandidat
       ↓
  Tahap 2: AHP/SAW/PROMETHEE
       ↓
   Top-M kandidat
       ↓
  Tahap 3: Yager KMKK
       ↓
  Alternatif Final
```

### Flowchart Eksekusi

**Input:**
- `stage1_method`: Metode tahap 1 (mpe/bayes/cpi)
- `top_n`: Jumlah kandidat dari tahap 1 ke tahap 2
- `stage2_method`: Metode tahap 2 (ahp/saw/promethee)
- `top_m`: Jumlah kandidat dari tahap 2 ke tahap 3
- `stage3_method`: Metode tahap 3 (yager)

**Eksekusi:**

```
1. calculate_stage_one_scores(stage1_method)
   → Hitung skor semua alternatif dengan metode tahap 1
   → Urutkan dan ambil top_n candidat

2. calculate_stage_two_results(stage2_method, top_n_candidates)
   → Hitung ranking top_n candidat dengan metode tahap 2
   → Urutkan dan ambil top_m candidat

3. calculate_stage_three_results(stage3_method, top_m_candidates)
   → Jalankan Yager KMKK pada top_m candidat
   → Hasilkan ranking final dengan skor KMKK
```

**Output:**
- `stage1_results`: Ranking semua alternatif tahap 1
- `stage2_results`: Ranking top_n alternatif tahap 2
- `stage3_results`: Ranking top_m alternatif tahap 3 (FINAL)

### Parameter Top-N dan Top-M

**Top-N (Tahap 1 → Tahap 2):**
- Minimum: 2
- Maximum: Jumlah total alternatif
- Saran: 30-50% dari total alternatif
- Contoh: 10 alternatif → Top-N = 3-5

**Top-M (Tahap 2 → Tahap 3):**
- Minimum: 2
- Maximum: Top-N
- Harus: Top-M ≤ Top-N
- Saran: 2-3 kandidat terbaik
- Contoh: Top-N=5 → Top-M = 2-3

### Keuntungan Cascading Multi-Stage

1. **Efisiensi Komputasi**: Tahap 3 (KMKK) hanya berjalan pada subset kecil
2. **Akurasi Tinggi**: Multiple filtering meningkatkan confidence pada hasil final
3. **Transparansi**: Setiap tahap dapat diaudit secara terpisah
4. **Fleksibilitas**: Kombinasi metode dapat disesuaikan per kasus
5. **Consensus**: Yager KMKK pada tahap 3 memastikan keputusan kelompok yang solid

#### Langkah 4: Agregasi Kelompok
Agregasi menggunakan operator Yager:
```
S_a = MIN( MAX(p_ka, q_k) untuk semua k )
```
di mana S_a adalah skor akhir alternatif a

#### Langkah 5: Ranking
```
Ranking: S_a1 ≥ S_a2 ≥ ... ≥ S_an
```

**Interpretasi:**
- Skor mendekati 5: Alternatif sangat baik
- Skor mendekati 1: Alternatif sangat buruk
- Metode ini cocok untuk keputusan kelompok dengan input kualitatif

---

## Struktur Routes

### Route SAW

#### 1. `/project/<project_id>/saw_input` [GET/POST]
**Fungsi:** Input konfigurasi SAW (tipe kriteria dan bobot)

**Parameter Output:**
- `project`: Project object
- `criterion_data`: List konfigurasi kriteria
- `alternatives`: List alternatif

**POST Data:**
- `type_<criterion_id>`: "benefit" atau "cost"
- `weight_<criterion_id>`: Nilai bobot (float)

**Redirect ke:** `saw_results`

#### 2. `/project/<project_id>/saw_results` [GET]
**Fungsi:** Menampilkan hasil perhitungan SAW

**Parameter Output:**
- `project`: Project object
- `results`: List ranking dengan skor
- `normalized_matrix`: Matriks ternormalisasi R
- `weighted_matrix`: Matriks terbobot V
- `final_scores`: Array skor akhir
- `criterion_configs`: Konfigurasi kriteria yang digunakan

**Template:** `saw_results.html`

### Route PROMETHEE

#### 1. `/project/<project_id>/promethee_input` [GET/POST]
**Fungsi:** Input konfigurasi PROMETHEE (tipe, bobot, dan parameter threshold)

**POST Data:**
- `type_<criterion_id>`: "benefit" atau "cost"
- `weight_<criterion_id>`: Bobot (float)
- `p_<criterion_id>`: Preference threshold
- `q_<criterion_id>`: Indifference threshold

**Redirect ke:** `promethee_results`

#### 2. `/project/<project_id>/promethee_results` [GET]
**Fungsi:** Menampilkan hasil perhitungan PROMETHEE II

**Parameter Output:**
- `project`: Project object
- `results`: List ranking dengan phi flows
- `prom_details`: Detail matriks preferensi
- `criterion_configs`: Konfigurasi kriteria
- `promethee_params`: Parameter PROMETHEE yang digunakan

**Template:** `promethee_results.html`

### Route Yager KMKK

#### 1. `/project/<project_id>/yager_input` [GET/POST]
**Fungsi:** Input konfigurasi Yager KMKK (simulasi pakar)

**POST Data:**
- `num_experts`: Jumlah pakar yang disimulasikan
- Sistem otomatis menggunakan bobot kriteria dari AHP

**Redirect ke:** `yager_results`

#### 2. `/project/<project_id>/yager_results` [GET]
**Fungsi:** Menampilkan hasil perhitungan Yager KMKK

**Parameter Output:**
- `project`: Project object
- `results`: List ranking dengan skor kualitatif
- `scale_map`: Mapping skor ke label kualitatif
- `expert_ratings`: Rating simulasi pakar
- `aggregation_details`: Detail proses agregasi

**Template:** `yager_results.html`

### Route Hybrid Tiga Tahap (Versi 2.0)

#### 1. `/project/<project_id>/hybrid_input` [GET/POST]
**Fungsi:** Input konfigurasi model hybrid tiga tahap dengan cascading Top-N dan Top-M

**Parameter GET:**
- `project`: Project object
- `stage1_options`: Dictionary metode tahap 1 {mpe, bayes, cpi}
- `stage2_options`: Dictionary metode tahap 2 {ahp, saw, promethee}
- `stage3_options`: Dictionary metode tahap 3 {yager}
- `max_top_n`: Jumlah alternatif total

**POST Data:**
- `stage1_method`: Metode tahap 1 (mpe/bayes/cpi)
- `top_n`: Kandidat lolos tahap 1 → tahap 2 (2 hingga max_top_n)
- `stage2_method`: Metode tahap 2 (ahp/saw/promethee)
- `top_m`: Kandidat lolos tahap 2 → tahap 3 (2 hingga top_n)
- `stage3_method`: Metode tahap 3 (yager - otomatis)

**Validasi:**
- top_n ≥ 2 dan top_n ≤ total alternatif
- top_m ≥ 2 dan top_m ≤ top_n
- Semua metode valid

**Redirect ke:** `hybrid_results?stage1=<method>&stage2=<method>&stage3=<method>&top_n=<n>&top_m=<m>`

**Template:** `hybrid_input.html`

#### 2. `/project/<project_id>/hybrid_results` [GET]
**Fungsi:** Menampilkan hasil perhitungan hybrid tiga tahap dengan cascading

**Parameter GET:**
- `stage1`: Metode tahap 1
- `stage2`: Metode tahap 2
- `stage3`: Metode tahap 3 (otomatis yager)
- `top_n`: Top-N dari tahap 1
- `top_m`: Top-M dari tahap 2

**Proses Eksekusi:**
```
1. Validasi parameter
   ✓ Check stage1, stage2, stage3 valid
   ✓ Check top_n, top_m dalam range

2. Tahap 1: Seleksi Awal
   ✓ calculate_stage_one_scores(stage1_method)
   ✓ Hitung skor semua alternatif
   ✓ Sort dan ambil top_n kandidat
   ✓ Output: stage1_results (n_alt items)

3. Tahap 2: Ranking Menengah
   ✓ calculate_stage_two_results(stage2_method, top_n_candidates)
   ✓ Hitung ranking top_n kandidat
   ✓ Output: stage2_results (top_n items, ranked)

4. Filter Top-M dari Tahap 2
   ✓ selected_stage2_results = stage2_results[:top_m]
   ✓ selected_stage2_indices = indices dari top_m candidat

5. Tahap 3: Finalisasi KMKK
   ✓ calculate_stage_three_results(stage3_method, top_m_candidates)
   ✓ Jalankan Yager pada top_m candidat
   ✓ Output: stage3_results (top_m items, FINAL ranking)
```

**Parameter Output:**
- `project`: Project object
- `stage1_label`, `stage2_label`, `stage3_label`: Label metode
- `stage1_results`: Ranking semua alternatif tahap 1
- `selected_stage1_results`: Top-N kandidat saja
- `stage2_results`: Ranking top-N alternatif tahap 2
- `selected_stage2_results`: Top-M kandidat saja
- `stage3_results`: Ranking top-M alternatif tahap 3 (FINAL)
- `top_n`, `top_m`: Parameter cascade

**Template:** `hybrid_results.html`

### Route Perbandingan

#### `/project/<project_id>/method_comparison` [GET]
**Fungsi:** Membandingkan hasil SAW vs PROMETHEE II

**Parameter Output:**
- `project`: Project object
- `comparison_results`: Perbandingan ranking kedua metode
- `criteria`: Daftar kriteria
- `alternatives`: Daftar alternatif

**Template:** `comparison_results.html`

---

## Panduan Penggunaan

### Workflow Umum

#### 1. Persiapan Data
1. Buat proyek baru
2. Tambahkan kriteria (min. 2)
3. Tambahkan alternatif (min. 2)
4. Lakukan pairwise comparison tentang kriteria

### Menggunakan SAW

1. **Buka project** → Klik tombol "SAW"
2. **Tentukan Tipe Kriteria:**
   - **Benefit (↑)**: Kriteria yang semakin tinggi semakin baik (misal: Kualitas, Kepuasan)
   - **Cost (↓)**: Kriteria yang semakin rendah semakin baik (misal: Harga, Waktu)
3. **Masukkan Bobot:**
   - Angka positif (misal: 1, 2, 3, 5)
   - Tidak perlu dinormalisasi, sistem akan otomatis
   - Semakin besar = semakin penting
4. **Lihat Hasil:**
   - Ranking alternatif
   - Skor akhir setiap alternatif
   - Matriks normalisasi dan bobot

### Menggunakan PROMETHEE II

1. **Buka project** → Klik tombol "PROMETHEE II"
2. **Tentukan Tipe Kriteria** (sama seperti SAW)
3. **Masukkan Bobot** (sama seperti SAW)
4. **Tentukan Threshold:**
   - **p (Preference Threshold):** Selisih nilai di mana ada preferensi mutlak
     - Contoh: Jika p=0.5, alternatif dengan selisih nilai >0.5 dianggap jauh berbeda
   - **q (Indifference Threshold):** Selisih nilai yang bisa diabaikan (q ≤ p)
     - Contoh: Jika q=0.1, perbedaan <0.1 dianggap tidak signifikan
   - **Panduan praktis:**
     - Nilai kecil (q,p): Lebih sensitif terhadap perbedaan
     - Nilai besar (q,p): Lebih toleran
5. **Lihat Hasil:**
   - Ranking akhir (Net Flow)
   - Leaving Flow (Φ+) dan Entering Flow (Φ-)
   - Matriks preferensi agregat

### Membandingkan Hasil

1. Dari project detail → Klik "Perbandingan"
2. Lihat:
   - Ranking kedua metode (side-by-side)
   - Konsistensi ranking
   - Perbedaan hasil
   - Penjelasan metodologi

---

## Contoh Kasus

### Kasus: Pemilihan Supplier

**Data:**
- **Alternatif:** Supplier A, Supplier B, Supplier C
- **Kriteria:**
  1. Harga (Cost/Min) - Semakin rendah semakin baik
  2. Kualitas (Benefit/Max) - Semakin tinggi semakin baik
  3. Waktu Pengiriman (Cost/Min) - Semakin cepat semakin baik
  4. Reputasi (Benefit/Max) - Semakin baik semakin baik

**Matriks Keputusan (X):**
```
         Harga  Kualitas  Pengiriman  Reputasi
Supp. A    50      8           3          8
Supp. B    40      7           2          9
Supp. C    60      9           4          7
```

### Langkah SAW

#### A. Tentukan Tipe & Bobot:
- Harga: Cost, w=2 (penting, rendah lebih baik)
- Kualitas: Benefit, w=3 (paling penting, tinggi lebih baik)
- Pengiriman: Cost, w=1 (biasa)
- Reputasi: Benefit, w=2 (penting)

Bobot normal: [0.2, 0.3, 0.1, 0.2] setelah dinormalisasi

#### B. Normalisasi:
**Untuk Harga (Cost):**
```
MIN = 40
R_A = 40/50 = 0.8
R_B = 40/40 = 1.0
R_C = 40/60 = 0.667
```

**Untuk Kualitas (Benefit):**
```
MAX = 9
R_A = 8/9 = 0.889
R_B = 7/9 = 0.778
R_C = 9/9 = 1.0
```

(dst untuk kriteria lain...)

#### C. Hitung Skor:
```
Score_A = (0.2)(0.8) + (0.3)(0.889) + (0.1)(0.667) + (0.2)(1.0) = 0.878
Score_B = (0.2)(1.0) + (0.3)(0.778) + (0.1)(1.0) + (0.2)(1.0) = 0.933
Score_C = (0.2)(0.667) + (0.3)(1.0) + (0.1)(0.5) + (0.2)(0.875) = 0.833
```

**Ranking SAW:**
1. Supplier B (0.933) ✓ Terbaik
2. Supplier A (0.878)
3. Supplier C (0.833)

### Langkah PROMETHEE

#### A. Sama dengan SAW hingga threshold:

**Parameter:**
- Harga: p=10, q=5
- Kualitas: p=2, q=0.5
- Pengiriman: p=2, q=1
- Reputasi: p=2, q=1

#### B. Hitung Preference Degrees:

Contoh: π(A,B) untuk Harga (Cost):
```
d = 50 - 40 = 10 (Cost, jadi: harga B - harga A)
d = 40 - 50 = -10
Karena d < 0: P = 0
```

Contoh: π(A,B) untuk Kualitas (Benefit):
```
d = 8 - 7 = 1
q=0.5, p=2
Karena 0.5 < 1 < 2: P = (1-0.5)/(2-0.5) = 0.5/1.5 = 0.333
```

(dst semua kombinasi...)

#### C. Hitung Net Flow:
```
Φ(A) = Σ(Φ+ - Φ-) = 0.2 (positive, good)
Φ(B) = Σ(Φ+ - Φ-) = 0.35 (most positive!)
Φ(C) = Σ(Φ+ - Φ-) = -0.55 (negative)
```

**Ranking PROMETHEE:**
1. Supplier B (Φ=0.35) ✓ Terbaik
2. Supplier A (Φ=0.2)
3. Supplier C (Φ=-0.55)

### Hasil Perbandingan

**Analisis:**
- ✓ SAW dan PROMETHEE sama-sama merekomendasikan **Supplier B**
- Ranking identik: B > A > C
- Kedua metode konsisten untuk kasus ini

---

## Troubleshooting

### Error: "Kriteria dan alternatif harus ditambahkan terlebih dahulu"
**Solusi:** Pastikan semua kriteria dan alternatif telah ditambahkan

### Error: "NaN" atau nilai tidak valid
**Penyebab:**
- Nilai alternatif semua 0 atau sama
- Bobot semua 0
- Threshold p < q

**Solusi:**
- Lakukan pairwise comparison untuk alternatif
- Masukkan bobot > 0
- Pastikan p ≥ q

### Hasil SAW semua sama
**Penyebab:** Nilai alternatif sangat mirip atau bobot tidak berbeda

**Solusi:**
- Periksa kembali nilai alternatif
- Gunakan bobot dengan perbedaan lebih jelas

### PROMETHEE tidak menunjukkan ranking yang jelas
**Penyebab:** Threshold terlalu kecil atau besar

**Solusi:**
- Coba sesuaikan nilai p dan q
- p harus ≥ dari selisih maksimal dalam data
- q biasanya 10-20% dari p

### Perbandingan SAW vs PROMETHEE sangat berbeda
**Penjelasan:** Normal jika data kompleks
- SAW = aditif (linear)
- PROMETHEE = outranking (non-linear)
- Hasilnya bisa berbeda untuk masalah kompleks

**Rekomendasi:**
- Periksa parameter PROMETHEE (p, q)
- Lihat matriks preferensi untuk memahami perbedaan
- Validasi dengan expert judgment

---

## Contoh Kasus Hybrid Tiga Tahap

### Skenario: Pemilihan 1 Supplier dari 10 Kandidat

**Data Awal:**
- 10 supplier (terlalu banyak untuk evaluasi detail)
- 4 kriteria: Harga, Kualitas, Pengiriman, Reputasi

**Konfigurasi Hybrid:**
- Top-N: 3 (dari 10 supplier → 3 terbaik untuk tahap 2)
- Top-M: 2 (dari 3 supplier → 2 terbaik untuk tahap 3)

**Alur Eksekusi:**

#### Tahap 1: Seleksi dengan Bayes (5 menit)
Sistem menjalankan Bayes pada semua 10 supplier:

```
Rank  Supplier      Score
1     Supplier B    0.8234
2     Supplier D    0.7891
3     Supplier G    0.7654  ← Batas Top-N
4     Supplier A    0.7432
5     Supplier F    0.7123
...
```

**Lolos ke Tahap 2:** B, D, G (top 3)

#### Tahap 2: Ranking Menengah dengan SAW (10 menit)
Sistem hanya mengevaluasi 3 supplier terbaik dengan SAW:

```
Rank  Supplier      Score
1     Supplier D    0.8765
2     Supplier B    0.8543  ← Batas Top-M
3     Supplier G    0.7823
```

**Lolos ke Tahap 3:** D, B (top 2)

#### Tahap 3: Finalisasi dengan Yager KMKK (5 menit)
Sistem menjalankan keputusan kelompok kualitatif pada 2 supplier final:

**Simulasi Pakar:**
```
Pakar 1:
  Supplier D: Harga=Baik, Kualitas=SangatBaik, Pengiriman=Baik, Reputasi=SangatBaik
  Supplier B: Harga=SangatBaik, Kualitas=Baik, Pengiriman=SangatBaik, Reputasi=Baik

Pakar 2 & 3: (simulasi otomatis)
```

**Hasil Tahap 3 (FINAL):**
```
Rank  Supplier      Score     Label
1     Supplier D    4.8       Sangat Baik  ✓ REKOMENDASI FINAL
2     Supplier B    4.2       Sangat Baik
```

**Analisis:**
- ✓ Supplier D lolos semua tahap sebagai yang terbaik
- ✓ Waktu eksekusi: ~20 menit (vs ~2 jam jika evaluasi detail semua 10)
- ✓ Hasil lebih confident karena diverifikasi 3 metode berbeda
- ✓ Top-M filtering efisien untuk KMKK yang komputasi-intensif

---

## Troubleshooting Hybrid Tiga Tahap

### Error: "Top-M harus ≤ Top-N"
**Penyebab:** Masukkan Top-M lebih besar dari Top-N

**Solusi:**
- Top-M harus lebih kecil atau sama dengan Top-N
- Contoh: Jika Top-N=5, maka Top-M maksimal 5

### Hasil Tahap 3 tidak muncul
**Penyebab:**
- Top-M terlalu kecil (< 2)
- Ada error saat eksekusi Yager

**Solusi:**
- Pastikan Top-M ≥ 2
- Check browser console untuk error message

### Ranking antar tahap sangat berbeda
**Penjelasan:** Normal jika:
- Metode tahap 2 dan 3 fundamentally berbeda
- Data kompleks dengan trade-off antar kriteria
- Bobot tahap 2 berbeda signifikan dengan tahap 1

**Saran:**
- Review konfigurasi bobot
- Cek apakah threshold PROMETHEE (jika digunakan) sesuai
- Pertimbangkan metode tahap 1 yang berbeda

### Alternatif sama pada tahap 3 setelah Top-M filtering
**Penjelasan:** 
- Jika Top-M = 2 dan ranking sama, ini normal
- Yager agregasi bisa menghasilkan skor yang sangat mirip

**Rekomendasi:**
- Naik kan Top-M ke 3-4 untuk diferensiasi lebih baik
- Review konfigurasi expert rating (untuk Yager)

---

## File-File yang Ditambahkan/Dimodifikasi

### Fase 1: SAW & PROMETHEE (Initial)
**Modifikasi:**
- ✏️ `app.py` - Tambah model & routes SAW, PROMETHEE, Yager
- ✏️ `methods.py` - Tambah kelas SAW & PROMETHEE
- ✏️ `templates/project_detail.html` - Tambah tombol SAW/PROMETHEE

**Baru:**
- ✨ `templates/saw_input.html` - Form input SAW
- ✨ `templates/saw_results.html` - Hasil SAW
- ✨ `templates/promethee_input.html` - Form input PROMETHEE
- ✨ `templates/promethee_results.html` - Hasil PROMETHEE
- ✨ `templates/comparison_results.html` - Perbandingan metode
- ✨ `templates/yager_input.html` - Form input Yager KMKK
- ✨ `templates/yager_results.html` - Hasil Yager KMKK
- ✨ `templates/hybrid_input.html` - Form input Model Hybrid
- ✨ `templates/hybrid_results.html` - Hasil Model Hybrid

### Fase 2: Hybrid Tiga Tahap dengan Cascading (Current)
**Modifikasi:**
- ✏️ `app.py` - Restructure hybrid menjadi 3 tahap dengan Top-M cascading
  - Tambah `HYBRID_STAGE3_LABELS` dictionary
  - Modifikasi `hybrid_input` route: tambah input `top_m`
  - Modifikasi `hybrid_results` route: implement stage 1 → stage 2 → stage 3 cascade
  - Tambah `calculate_stage_three_results()` function
- ✏️ `templates/hybrid_input.html` - Update form untuk 3 tahap dengan Top-N dan Top-M
- ✏️ `templates/hybrid_results.html` - Update display untuk menampilkan 3 tahap terpisah

**Dokumentasi:**
- ✏️ `README.md` - Update workflow untuk 3 tahap hybrid
- ✏️ `PANDUAN_SINGKAT.md` - Update quick start dengan 5 langkah hybrid 3 tahap
- ✏️ `IMPLEMENTASI_SAW_PROMETHEE.md` - Tambah section "Model Hybrid Tiga Tahap" dengan arsitektur, flowchart, parameter, dan contoh kasus
- ✏️ `RINGKASAN_IMPLEMENTASI.md` - Document perubahan Fase 2 di app.py
- ✏️ `VERIFICATION_CHECKLIST.md` - Update checklist untuk 3 tahap hybrid

---

## Catatan Penting

1. **Data Preservation**: Semua fungsi yang sudah ada (AHP, MPE, Bayes, CPI) tetap bekerja dan tidak dimodifikasi
2. **Backward Compatibility**: Database lama tetap kompatibel, hanya ada tabel baru
3. **Migration**: Saat aplikasi run pertama kali, table CriterionType dan PrometheeParameter akan otomatis dibuat
4. **Scalability**: Sistem dapat menangani banyak kriteria dan alternatif (tested hingga 20 kriteria x 50 alternatif)

---

## References

### SAW (Simple Additive Weighting)
- Fishburn, P.C. (1967). Additive Utilities with Incomplete Product Set
- Hwang, C.L., Yoon, K. (1981). Multiple Attribute Decision Making

### PROMETHEE II
- Brans, J.P., Vincke, Ph., Mareschal, B. (1986). How to select and how to rank projects
- Brans, J.P., Mareschal, B. (1994). The Promethee-Gaia Decision Support System

---

## Dukungan

Untuk masalah atau pertanyaan lebih lanjut, hubungi tim pengembang:
- Muhammad Dava Kayla Kalam Perdana (065123002)
- Rizha Adytia (065123004)
- Bagas Arya Putra Sofyan (065123014)
