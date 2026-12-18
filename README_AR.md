# Print Studio

برنامج عربي/إنجليزي لتصفيف ملفات PDF وتجهيزها للطباعة.

## التشغيل من المصدر

يتطلب Python 3.9 أو أحدث:

```bat
python -m pip install pypdf pypdfium2 pillow tkinterdnd2
python print_studio.py
```

## الاختبارات

```bat
python -m pip install pytest
python -m pytest -q test_print_studio.py
```

## بناء نسخة Windows

شغّل `build_exe.bat` على Windows. يثبت السكربت المتطلبات ويشغّل الاختبارات ثم يبني `dist\\Print Studio.exe`.

يجب تنفيذ البناء على Windows. لم يُنفذ اختبار واجهة رسومية تفاعلي في بيئة التطوير الحالية.
