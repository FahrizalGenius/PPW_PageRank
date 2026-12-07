#!/usr/bin/env python3
"""
unduh_pdf.py — Mengunduh seluruh file PDF dari referensi hasil crawling SLR
Mencari tautan Open Access legal via Unpaywall, OpenAlex, Semantic Scholar, dan Elsevier API.
Mencatat file PDF yang berhasil diunduh dan membuat daftar referensi yang tidak dapat diunduh (paywall/gagal).
"""

import argparse
import csv
import os
import re
import sys
import time
from pathlib import Path
import requests

def sanitize_filename(name, max_len=60):
    name = re.sub(r'[\\/*?:"<>|]', '', name)
    name = re.sub(r'\s+', '_', name).strip('_')
    return name[:max_len]

def get_oa_pdf_url(doi, email="user@kampus.ac.id", elsevier_key="", session=None):
    if not session:
        session = requests.Session()
    
    clean_doi = doi.strip().lower()
    clean_doi = re.sub(r"^(https?://(dx\.)?doi\.org/|doi:)", "", clean_doi)
    if not clean_doi:
        return None, "DOI kosong"

    # 1. Coba Unpaywall API
    try:
        url = f"https://api.unpaywall.org/v2/{clean_doi}?email={email}"
        r = session.get(url, timeout=15)
        if r.status_code == 200:
            data = r.json()
            best_oa = data.get("best_oa_location")
            if best_oa and best_oa.get("url_for_pdf"):
                return best_oa["url_for_pdf"], "Unpaywall (Open Access)"
            if best_oa and best_oa.get("url"):
                oa_url = best_oa["url"]
                if oa_url.lower().endswith(".pdf"):
                    return oa_url, "Unpaywall (Open Access)"
    except Exception:
        pass

    # 2. Coba OpenAlex API
    try:
        url = f"https://api.openalex.org/works/https://doi.org/{clean_doi}"
        headers = {"User-Agent": f"slr-downloader/1.0 (mailto:{email})"}
        r = session.get(url, headers=headers, timeout=15)
        if r.status_code == 200:
            data = r.json()
            best = data.get("best_oa_location") or {}
            if best.get("pdf_url"):
                return best["pdf_url"], "OpenAlex (Open Access)"
            primary = data.get("primary_location") or {}
            if primary.get("pdf_url"):
                return primary["pdf_url"], "OpenAlex (Primary OA)"
    except Exception:
        pass

    # 3. Coba Semantic Scholar API
    try:
        url = f"https://api.semanticscholar.org/graph/v1/paper/{clean_doi}?fields=openAccessPdf"
        r = session.get(url, timeout=15)
        if r.status_code == 200:
            data = r.json()
            oa_info = data.get("openAccessPdf")
            if oa_info and oa_info.get("url"):
                return oa_info["url"], "Semantic Scholar (Open Access)"
    except Exception:
        pass

    # 4. Coba Elsevier Article Retrieval API jika key tersedia dan DOI Elsevier
    if elsevier_key:
        try:
            els_url = f"https://api.elsevier.com/content/article/doi/{clean_doi}"
            headers = {"X-ELS-APIKey": elsevier_key, "Accept": "application/pdf"}
            r = session.get(els_url, headers=headers, stream=True, timeout=15)
            if r.status_code == 200 and "pdf" in r.headers.get("Content-Type", "").lower():
                return els_url, "Elsevier API Direct"
        except Exception:
            pass

    return None, "Paywalled / Tidak tersedia versi Open Access publik"

def download_file(url, out_path, session=None, headers=None):
    if not session:
        session = requests.Session()
    default_headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/115.0.0.0 Safari/537.36",
        "Accept": "application/pdf,*/*",
    }
    if headers:
        default_headers.update(headers)

    r = session.get(url, headers=default_headers, stream=True, timeout=45, allow_redirects=True)
    if r.status_code != 200:
        return False, f"HTTP {r.status_code}"

    # Verifikasi apakah benar-benar PDF (cek magic header %PDF)
    first_chunk = b""
    with open(out_path, "wb") as f:
        for chunk in r.iter_content(chunk_size=8192):
            if not chunk:
                continue
            if not first_chunk:
                first_chunk = chunk
                if not first_chunk.startswith(b"%PDF") and "pdf" not in r.headers.get("Content-Type", "").lower():
                    # Bukan file PDF asli (kemungkinan halaman landing/HTML login)
                    f.close()
                    out_path.unlink(missing_ok=True)
                    return False, "File yang diterima berupa halaman HTML/Web, bukan file PDF asli"
            f.write(chunk)
            
    if out_path.exists() and out_path.stat().st_size < 1000:
        out_path.unlink(missing_ok=True)
        return False, "Ukuran file terlalu kecil (< 1 KB), berkas tidak valid"
        
    return True, "Sukses"

def proses_unduh_pdf(csv_file="Hasil_slr/hasil_gabungan.csv", out_dir="Hasil_slr/pdf",
                      email="user@kampus.ac.id", elsevier_key=""):
    csv_path = Path(csv_file)
    if not csv_path.exists():
        print(f"[ERROR] File referensi {csv_path} tidak ditemukan!")
        print("Pastikan crawling selesai terlebih dahulu sebelum mengunduh PDF.")
        return

    out_folder = Path(out_dir)
    out_folder.mkdir(parents=True, exist_ok=True)

    with open(csv_path, "r", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        records = list(reader)

    print(f"\n=======================================================")
    print(f" Memulai Pengunduhan PDF untuk {len(records)} Dokumen")
    print(f" Folder Penyimpanan: {out_folder.resolve()}")
    print(f"=======================================================\n")

    session = requests.Session()
    berhasil = []
    gagal = []

    for i, rec in enumerate(records, start=1):
        title = rec.get("title", "Tanpa Judul")
        authors = rec.get("authors", "").split(";")[0].strip() or "Anonim"
        year = rec.get("year", "XXXX")
        doi = rec.get("doi", "").strip()

        print(f"[{i}/{len(records)}] Memeriksa: {title[:70]}...")

        if not doi:
            print("   -> GAGAL: Tidak memiliki DOI.")
            gagal.append({
                **rec,
                "doi_url": "",
                "alasan_gagal": "Tidak memiliki DOI"
            })
            continue

        pdf_url, source_info = get_oa_pdf_url(doi, email=email, elsevier_key=elsevier_key, session=session)
        doi_link = f"https://doi.org/{doi}"

        if not pdf_url:
            print(f"   -> GAGAL: {source_info}")
            gagal.append({
                **rec,
                "doi_url": doi_link,
                "alasan_gagal": source_info
            })
            time.sleep(0.3)
            continue

        # Susun nama file PDF
        safe_title = sanitize_filename(title, 40)
        safe_author = sanitize_filename(authors, 20)
        pdf_filename = f"{i:03d}_{safe_author}_{year}_{safe_title}.pdf"
        dest_file = out_folder / pdf_filename

        # Download PDF
        headers = {}
        if source_info == "Elsevier API Direct":
            headers["X-ELS-APIKey"] = elsevier_key

        success, msg = download_file(pdf_url, dest_file, session=session, headers=headers)
        if success:
            print(f"   -> BERHASIL diunduh via {source_info} -> {pdf_filename}")
            berhasil.append({
                **rec,
                "pdf_filename": pdf_filename,
                "pdf_path": str(dest_file.resolve()),
                "pdf_url": pdf_url,
                "sumber_pdf": source_info
            })
        else:
            print(f"   -> GAGAL UNDUH: {msg} (URL: {pdf_url[:60]}...)")
            gagal.append({
                **rec,
                "doi_url": doi_link,
                "alasan_gagal": f"Gagal mengunduh ({msg})"
            })

        time.sleep(0.5)

    # Simpan hasil laporan CSV
    parent_dir = csv_path.parent
    berhasil_csv = parent_dir / "pdf_berhasil.csv"
    gagal_csv = parent_dir / "pdf_gagal_unduh.csv"

    if berhasil:
        fieldnames = list(berhasil[0].keys())
        with open(berhasil_csv, "w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(berhasil)

    if gagal:
        fieldnames = list(gagal[0].keys())
        with open(gagal_csv, "w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(gagal)

    print("\n=======================================================")
    print(" RINGKASAN PENGUNDUHAN PDF:")
    print(f"   Total Referensi          : {len(records)}")
    print(f"   PDF Berhasil Diunduh     : {len(berhasil)} ({len(berhasil)/len(records)*100:.1f}%) -> {berhasil_csv.name}")
    print(f"   PDF Tidak Dapat Diunduh  : {len(gagal)} ({len(gagal)/len(records)*100:.1f}%) -> {gagal_csv.name}")
    print(f"   Folder File PDF          : {out_folder.resolve()}")
    print("=======================================================\n")

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Unduh PDF dari daftar referensi SLR")
    parser.add_argument("--csv", default="Hasil_slr/hasil_gabungan.csv", help="Lokasi file hasil_gabungan.csv")
    parser.add_argument("--out", default="Hasil_slr/pdf", help="Folder penyimpanan file PDF")
    parser.add_argument("--email", default="", help="Email polite pool OpenAlex/Unpaywall")
    parser.add_argument("--scopus-key", default="", help="Elsevier API Key (jika ada)")
    args = parser.parse_args()

    proses_unduh_pdf(
        csv_file=args.csv,
        out_dir=args.out,
        email=args.email or os.environ.get("OPENALEX_EMAIL", "slr@kampus.ac.id"),
        elsevier_key=args.scopus_key or os.environ.get("SCOPUS_API_KEY", "")
    )
