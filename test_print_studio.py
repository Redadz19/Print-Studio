"""Structural and PDF integration tests for Print Studio's imposition engine."""
from pathlib import Path

import pytest
from pypdf import PdfReader, PdfWriter

import print_studio as ps


@pytest.fixture()
def sample_pdf(tmp_path):
    path = tmp_path / "sample.pdf"
    writer = PdfWriter()
    for _ in range(32):
        writer.add_blank_page(width=420, height=595)
    with path.open("wb") as stream:
        writer.write(stream)
    return path


def test_folded_layout_tables_are_consistent():
    ps.check_layouts()


@pytest.mark.parametrize(
    "mode,per_sig,expected_sheets",
    [
        (ps.MODE_FOLDED, 16, 4),
        (ps.MODE_FOLDED, 0, 2),
        (ps.MODE_NESTED, 16, 16),
    ],
)
def test_book_imposition_creates_expected_pdf_pages(sample_pdf, tmp_path, mode, per_sig, expected_sheets):
    job = ps.Job(mode=mode, per_sig=per_sig, crop=False, fold=False)
    output = tmp_path / f"{mode}_{per_sig}.pdf"
    result = ps.impose(job, str(sample_pdf), str(output))
    assert output.is_file()
    assert len(PdfReader(str(output)).pages) == expected_sheets
    assert result["pages"] == 32


def test_repeat_imposition(sample_pdf, tmp_path):
    job = ps.Job(
        mode=ps.MODE_REPEAT,
        sheet_w=320,
        sheet_h=450,
        rep_cols=2,
        rep_rows=2,
        crop=False,
        fold=False,
    )
    output = tmp_path / "repeat.pdf"
    ps.impose(job, str(sample_pdf), str(output))
    assert len(PdfReader(str(output)).pages) == 32


def test_split_front_and_back_files(sample_pdf, tmp_path):
    job = ps.Job(mode=ps.MODE_FOLDED, per_sig=16, split_files=True, crop=False, fold=False)
    output = tmp_path / "split.pdf"
    result = ps.impose(job, str(sample_pdf), str(output))
    assert len(PdfReader(str(output)).pages) == 4
    front, back = tmp_path / "split_front.pdf", tmp_path / "split_back.pdf"
    assert front in map(Path, result["files"])
    assert back in map(Path, result["files"])
    assert len(PdfReader(str(front)).pages) == 2
    assert len(PdfReader(str(back)).pages) == 2


def test_cover_is_exported_separately(sample_pdf, tmp_path):
    job = ps.Job(mode=ps.MODE_FOLDED, per_sig=16, cover="outer", crop=False, fold=False)
    output = tmp_path / "cover.pdf"
    result = ps.impose(job, str(sample_pdf), str(output))
    cover = tmp_path / "cover_cover.pdf"
    assert cover in map(Path, result["files"])
    assert len(PdfReader(str(cover)).pages) == 1


def test_invalid_page_range_is_rejected():
    with pytest.raises(ps.UserError):
        ps.parse_range("1-999", 32)


@pytest.mark.parametrize(
    "field,value",
    [("page_w", float("nan")), ("sheet_h", float("inf")), ("price", float("nan"))],
)
def test_non_finite_job_values_are_rejected(field, value):
    job = ps.Job(crop=False, fold=False)
    setattr(job, field, value)
    with pytest.raises(ps.UserError):
        job.validate()


def test_unknown_imposition_mode_is_rejected():
    job = ps.Job(mode="unknown", crop=False, fold=False)
    with pytest.raises(ps.UserError):
        job.validate()


def test_zero_copies_are_rejected():
    job = ps.Job(copies=0, crop=False, fold=False)
    with pytest.raises(ps.UserError):
        job.validate()
