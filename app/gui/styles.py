"""Shared styling and formatting helpers for recovery-tool GUI."""

from __future__ import annotations


def format_bytes(size: int) -> str:
    """Format byte counts cleanly for human display."""
    if size < 1024:
        return f"{size} B"
    if size < 1024 * 1024:
        return f"{size / 1024:.1f} KB"
    return f"{size / (1024 * 1024):.2f} MB"


APP_STYLESHEET = """
QMainWindow, QWidget {
    background-color: #f6f8fa;
    color: #1f2328;
    font-family: "Segoe UI", "SF Pro Text", "Helvetica Neue", Arial, sans-serif;
    font-size: 13px;
}

QLabel#TitleLabel {
    font-size: 22px;
    font-weight: 700;
    color: #0d1117;
}

QLabel#SubtitleLabel {
    font-size: 13px;
    color: #57606a;
}

QLabel#SectionHeader {
    font-size: 14px;
    font-weight: 600;
    color: #0d1117;
    margin-top: 6px;
}

QFrame#Card {
    background-color: #ffffff;
    border: 1px solid #d0d7de;
    border-radius: 8px;
}

QFrame#NoticeBanner {
    background-color: #ddf4ff;
    border: 1px solid #54aeff;
    border-radius: 6px;
}

QFrame#WarningBanner {
    background-color: #fff8c5;
    border: 1px solid #d4a72c;
    border-radius: 6px;
}

QFrame#SuccessBanner {
    background-color: #dafbe1;
    border: 1px solid #4ac26b;
    border-radius: 6px;
}

QLineEdit {
    background-color: #ffffff;
    border: 1px solid #d0d7de;
    border-radius: 6px;
    padding: 7px 10px;
    font-size: 13px;
}

QLineEdit:focus {
    border: 1.5px solid #0969da;
}

QPushButton {
    background-color: #f6f8fa;
    border: 1px solid #d0d7de;
    border-radius: 6px;
    padding: 7px 14px;
    font-weight: 500;
}

QPushButton:hover {
    background-color: #eaeef2;
}

QPushButton:disabled {
    color: #8c959f;
    background-color: #f6f8fa;
}

QPushButton#PrimaryButton {
    background-color: #0969da;
    color: #ffffff;
    border: 1px solid #0969da;
    font-weight: 600;
    padding: 8px 18px;
}

QPushButton#PrimaryButton:hover {
    background-color: #0860ca;
}

QPushButton#PrimaryButton:disabled {
    background-color: #80b4ef;
    border-color: #80b4ef;
    color: #ffffff;
}

QPushButton#DangerButton {
    background-color: #cf222e;
    color: #ffffff;
    border: 1px solid #cf222e;
    font-weight: 600;
}

QTableWidget, QListWidget, QPlainTextEdit {
    background-color: #ffffff;
    border: 1px solid #d0d7de;
    border-radius: 6px;
    gridline-color: #eaeef2;
}

QHeaderView::section {
    background-color: #f6f8fa;
    border: none;
    border-bottom: 1px solid #d0d7de;
    padding: 6px 8px;
    font-weight: 600;
    color: #24292f;
}

QProgressBar {
    border: 1px solid #d0d7de;
    border-radius: 6px;
    background-color: #eaeef2;
    text-align: center;
    height: 20px;
}

QProgressBar::chunk {
    background-color: #0969da;
    border-radius: 5px;
}
"""
