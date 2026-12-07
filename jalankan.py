# =============================================================================
# jalankan.py — Menjalankan slr_fetch.py & unduh_pdf.py secara otomatis
# =============================================================================
import os
import sys
from pathlib import Path

# ----------------------------- PENGATURAN ------------------------------------
# 1. API Keys (Isi di sini jika belum dipasang di environment variable):
SCOPUS_API_KEY = os.environ.get("SCOPUS_API_KEY", "3d458a6964f0de9aebae4895f94d6da1")       # Key Elsevier (untuk Scopus & ScienceDirect)
WOS_API_KEY = os.environ.get("WOS_API_KEY", "35f7b72ca5a002c9bcc5c29f9622f1824c91595b")             # Key Clarivate WoS Starter API (opsional)
EMAIL = os.environ.get("OPENALEX_EMAIL", "230411100056@student.trunojoyo.ac.id")  # Email institusi untuk Unpaywall & OpenAlex

# 2. Database Sumber:
# Hapus "wos" jika belum memiliki API Key Clarivate WoS.
DATABASE = ["scopus", "sciencedirect","wos"]
if WOS_API_KEY:
    DATABASE.append("wos")

FILE_KUERI = "kueri.py"         # File kueri pencarian
FOLDER_HASIL = "Hasil_slr"      # Folder penyimpanan metadata & log
LENGKAPI_ABSTRAK = True         # Lengkapi abstrak via OpenAlex & Semantic Scholar
UNDUH_PDF = True                # Otomatis unduh semua file PDF setelah crawling
FOLDER_PDF = "Hasil_slr/pdf"    # Folder penyimpanan file PDF
# -----------------------------------------------------------------------------

FOLDER = Path(__file__).resolve().parent
os.chdir(FOLDER)
sys.path.insert(0, str(FOLDER))

# Pasang key ke environment
if SCOPUS_API_KEY:
    os.environ["SCOPUS_API_KEY"] = SCOPUS_API_KEY
if WOS_API_KEY:
    os.environ["WOS_API_KEY"] = WOS_API_KEY
if EMAIL:
    os.environ["OPENALEX_EMAIL"] = EMAIL

import slr_fetch  # noqa: E402

if SCOPUS_API_KEY:
    slr_fetch.SCOPUS_API_KEY = SCOPUS_API_KEY
if WOS_API_KEY:
    slr_fetch.WOS_API_KEY = WOS_API_KEY

argumen = ["slr_fetch.py", "--sources", *DATABASE,
           "--config", FILE_KUERI, "--out", FOLDER_HASIL]
if EMAIL:
    argumen += ["--email", EMAIL]
if not LENGKAPI_ABSTRAK:
    argumen.append("--no-enrich")

print("=" * 65)
print(" SISTEM CRAWLING SLR & PENGUNDUH PDF OTOMATIS")
print("=" * 65)
print(f" Database Aktif   : {', '.join(DATABASE)}")
print(f" File Kueri       : {FILE_KUERI}")
print(f" Unduh PDF        : {'Ya' if UNDUH_PDF else 'Tidak'}")
print("=" * 65)

sys.argv = argumen
try:
    slr_fetch.main()
except SystemExit as e:
    if e.code not in (None, 0):
        print(f"[ERROR] Proses crawling berhenti: {e.code}")

# Langkah pengunduhan PDF otomatis
csv_gabungan = Path(FOLDER_HASIL) / "hasil_gabungan.csv"
if UNDUH_PDF and csv_gabungan.exists():
    import unduh_pdf
    unduh_pdf.proses_unduh_pdf(
        csv_file=str(csv_gabungan),
        out_dir=FOLDER_PDF,
        email=EMAIL,
        elsevier_key=SCOPUS_API_KEY
    )
elif UNDUH_PDF:
    print(f"\n[INFO] {csv_gabungan} belum terbentuk, pengunduhan PDF dilewati.")
