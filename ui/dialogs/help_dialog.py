"""Ukrainian User Guide and Keyboard Shortcuts Dialog."""

from __future__ import annotations

from PySide6.QtWidgets import QDialog, QDialogButtonBox, QTextBrowser, QVBoxLayout

from config.settings import APP_NAME, APP_VERSION

HELP_HTML = f"""
<h2 style="color:#1E3A8A;">{APP_NAME} v{APP_VERSION}</h2>
<p>Настільний додаток Windows для створення односторонніх і двосторонніх листівок,
автоматичного оптимального компонування на аркушах A4/A5, експорту в PDF та прямого друку.</p>

<h3>Послідовність роботи</h3>
<ol>
  <li><b>Лицьова сторона:</b> завантажте або перетягніть зображення, оберіть розмір листівки
  (пресет або власний у мм/см/дюймах) та налаштуйте режим (<i>Fill, Fit, Stretch, Custom Crop</i>).</li>
  <li><b>Зворотна сторона (необов'язково):</b> додайте текст українською, логотип або фото,
  оберіть готове розміщення або вільно пересувайте, масштабуйте та повертайте елементи.</li>
  <li><b>Перегляд листівки:</b> перевірте обидві сторони у точному масштабі та переконайтеся у
  відсутності попереджень щодо DPI чи обрізання тексту.</li>
  <li><b>Підготовка до друку:</b> оберіть A4 або A5, вкажіть потрібну кількість листівок —
  програма автоматично розрахує найефективніше компонування. Перевірте суміщення сторін та
  натисніть <b>«Друк»</b> або <b>«Експорт у PDF»</b>.</li>
</ol>

<h3>Поради щодо ручного двостороннього друку</h3>
<ul>
  <li>Перед друком великої партії виконайте <b>Калібрування принтера</b> (кнопка у верхній панелі) —
  надрукуйте 1 тестовий аркуш, щоб точно визначити спосіб перевертання паперу та компенсацію зміщення X/Y.</li>
  <li>У режимі <b>«Перевірка суміщення»</b> ви бачите накладання перевернутої зворотної сторони на лицьову.</li>
  <li>Під час ручного друку програма спочатку друкує лише лицьові сторони, показує схему перевертання
  і чекає вашого підтвердження кнопкою <b>«Аркуші перевернуто — друкувати зворотну сторону»</b>.</li>
</ul>

<h3>Гарячі клавіші</h3>
<table cellpadding="4" cellspacing="0" border="0">
  <tr><td><b>Ctrl + N</b></td><td>Новий проєкт</td></tr>
  <tr><td><b>Ctrl + O</b></td><td>Відкрити проєкт (.postcard)</td></tr>
  <tr><td><b>Ctrl + S</b></td><td>Зберегти проєкт</td></tr>
  <tr><td><b>Ctrl + Shift + S</b></td><td>Зберегти проєкт як...</td></tr>
  <tr><td><b>Ctrl + Z</b></td><td>Скасувати дію (Undo)</td></tr>
  <tr><td><b>Ctrl + Y</b></td><td>Повернути дію (Redo)</td></tr>
  <tr><td><b>Delete</b></td><td>Видалити активний елемент на звороті</td></tr>
</table>
"""


class HelpDialog(QDialog):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"Довідка — {APP_NAME}")
        self.resize(640, 540)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 16)
        lay.setSpacing(12)
        browser = QTextBrowser()
        browser.setHtml(HELP_HTML)
        lay.addWidget(browser, 1)

        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        btns.button(QDialogButtonBox.StandardButton.Close).setText("Закрити")
        btns.rejected.connect(self.reject)
        btns.accepted.connect(self.accept)
        lay.addWidget(btns)
