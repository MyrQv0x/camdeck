"""The dark look of CamDeck, the same on every desktop."""
from pathlib import Path

from PySide6.QtGui import QColor, QIcon, QPalette

ACCENT = "#4f8cff"
DIM = "#6b6c73"  # text of disabled controls

COLORS = {
    QPalette.ColorRole.Window: "#1c1d21",
    QPalette.ColorRole.WindowText: "#e8e8ea",
    QPalette.ColorRole.Base: "#26272c",
    QPalette.ColorRole.AlternateBase: "#2c2d33",
    QPalette.ColorRole.Text: "#e8e8ea",
    QPalette.ColorRole.Button: "#2c2d33",
    QPalette.ColorRole.ButtonText: "#e8e8ea",
    QPalette.ColorRole.Light: "#3a3b42",
    QPalette.ColorRole.Midlight: "#33343a",
    QPalette.ColorRole.Mid: "#2a2b30",
    QPalette.ColorRole.Dark: "#141518",
    QPalette.ColorRole.Shadow: "#000000",
    QPalette.ColorRole.Highlight: ACCENT,
    QPalette.ColorRole.HighlightedText: "#ffffff",
    QPalette.ColorRole.ToolTipBase: "#2c2d33",
    QPalette.ColorRole.ToolTipText: "#e8e8ea",
    QPalette.ColorRole.PlaceholderText: DIM,
    QPalette.ColorRole.Link: ACCENT,
}

# Only plain widgets are styled here: combo boxes and spin boxes keep Fusion's arrows.
STYLE = f"""
#bar, #footer {{ background: #16171a; }}
#bar {{ border-bottom: 1px solid #2a2b31; }}
#footer {{ border-top: 1px solid #2a2b31; }}
#side {{ border-left: 1px solid #2a2b31; }}
#title {{ font-size: 15px; font-weight: 600; }}
#status {{ color: #a0a1a8; }}
#hint {{ background: #2a2414; color: #f5c451; border-radius: 6px; padding: 8px; }}
#pill {{ border-radius: 11px; padding: 3px 12px; font-weight: 600; }}
#pill[state="idle"] {{ background: #2c2d33; color: #a0a1a8; }}
#pill[state="busy"] {{ background: #4a3a12; color: #f5c451; }}
#pill[state="live"] {{ background: #e5484d; color: #ffffff; }}
#power {{ background: {ACCENT}; color: #ffffff; border: none; border-radius: 6px; padding: 6px 20px;
          font-weight: 600; min-width: 60px; }}
#power:hover {{ background: #6a9dff; }}
#power[active="true"] {{ background: #3a3b42; }}
#power[active="true"]:hover {{ background: #45464e; }}
#torch {{ background: rgba(0, 0, 0, 150); color: #ffffff; border: none; border-radius: 14px;
          padding: 5px 14px; }}
#torch:checked {{ background: #f5c451; color: #1c1d21; }}
#torch:disabled {{ color: {DIM}; }}
QToolBox::tab {{ background: #23242a; border-radius: 6px; padding: 6px 10px; font-weight: 600;
                 color: #c9cad0; }}
QToolBox::tab:selected {{ background: #2f3037; color: #ffffff; }}
"""


def icon():
    """The app icon. It stays empty, without an error, where Qt has no SVG plugin."""
    return QIcon(str(Path(__file__).with_name("icon.svg")))


def apply(app):
    app.setStyle("Fusion")
    palette = QPalette()
    for role, color in COLORS.items():
        palette.setColor(role, QColor(color))
    for role in (QPalette.ColorRole.WindowText, QPalette.ColorRole.Text, QPalette.ColorRole.ButtonText):
        palette.setColor(QPalette.ColorGroup.Disabled, role, QColor(DIM))
    for role in (QPalette.ColorRole.Base, QPalette.ColorRole.Button):
        palette.setColor(QPalette.ColorGroup.Disabled, role, QColor("#222327"))
    app.setPalette(palette)
    app.setStyleSheet(STYLE)


def restyle(widget, **properties):
    """Set properties the style sheet selects on, and draw the widget again with them."""
    for name, value in properties.items():
        widget.setProperty(name, value)
    widget.style().unpolish(widget)
    widget.style().polish(widget)
