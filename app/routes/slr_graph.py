"""Routes for Multi-Page SLR Citation & Co-Citation Graph Dashboard (terpisah dari Web Crawler)."""
from flask import Blueprint, render_template

slr_bp = Blueprint("slr", __name__, url_prefix="/slr")


@slr_bp.route("/")
def index():
    """Ringkasan KPI dan navigasi ke halaman-halaman Graf SLR."""
    return render_template("slr/index.html")


@slr_bp.route("/top-jurnal")
def top_jurnal():
    """Halaman Top Jurnal dengan Sitasi Tinggi."""
    return render_template("slr/top_jurnal.html")


@slr_bp.route("/graf-sitasi")
def graf_sitasi():
    """Halaman Graf Sitasi Paper-ke-Paper."""
    return render_template("slr/graf_sitasi.html")


@slr_bp.route("/kositasi-paper")
def kositasi_paper():
    """Halaman Graf Ko-Sitasi Paper."""
    return render_template("slr/kositasi_paper.html")


@slr_bp.route("/kositasi-jurnal")
def kositasi_jurnal():
    """Halaman Graf Ko-Sitasi Jurnal."""
    return render_template("slr/kositasi_jurnal.html")


@slr_bp.route("/tabel-paper")
def tabel_paper():
    """Halaman Daftar Top Paper Referensi & Paper SLR."""
    return render_template("slr/tabel_paper.html")
