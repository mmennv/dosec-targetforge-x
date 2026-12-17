# DoSec TargetForge | عرض Phase 15 من غير إنترنت

**مدة العرض المقترحة 5 دقايق.** اعرض التحقيق المحفوظ `inv_d8ed12dd86e8` الخاص بـ`@jack`. البيانات اتسجلت يوم 16 ديسمبر 2026 عن طريق xfetch، وهو وسيط خارجي. مفيش إثبات مستقل لتفويض X. الهدف توضيح إزاي نراجع دليل محفوظ ونفهم حدوده.

## قبل العرض

الأوامر دي لـmacOS وzsh. محتاج النسخة المحلية المجهزة بالـ`.venv` والـSQLite وملفات الأدلة والتقارير. Git لوحده مش بيشمل بيانات التشغيل. اقفل أي كتابة على الأصول أثناء النسخ. استخدم Terminal جديد.

```zsh
cd "/Users/menamohamed/Documents/Default Project/dosec-targetforge-x"
unset XFETCH_API_KEY
export STREAMLIT_BROWSER_GATHER_USAGE_STATS=false
test -s data/targetforge_x.sqlite3 && .venv/bin/python -m pytest -q -o addopts= \
  tests/test_phase15_offline.py::test_historical_preflight \
  tests/test_phase15_offline.py::test_archived_report_preflight
```

استنى **2 passed**. لو شوفت skip أو failure أو مفيش نتيجة، وقف وراجع الملفات. الاختبارين بيشتغلوا على نسخ مؤقتة وبيفحصوا SQLite والـhashes والـgraph ونسخ التقارير. مفيش استعلام رصيد.

## تشغيل العرض

في نفس الـTerminal استخدم نسخة منفصلة لكل عرض. أول 5 أوامر بتجهز المجلدات ومساراتها. لو أي أمر فشل وقف قبل تشغيل الواجهة.

```zsh
DEMO_DIR="$(mktemp -d)" && cp -Rp data reports "$DEMO_DIR/"
export TARGETFORGE_DATA_DIR="$DEMO_DIR/data"
export TARGETFORGE_DB_PATH="$DEMO_DIR/data/targetforge_x.sqlite3"
export TARGETFORGE_REPORTS_DIR="$DEMO_DIR/reports"
echo "$DEMO_DIR"
env -u XFETCH_API_KEY .venv/bin/python -m streamlit run dashboard/app.py \
  --server.address 127.0.0.1 --server.port 19765 --server.headless true \
  --server.fileWatcherType none --browser.gatherUsageStats false
```

افتح [Dashboard](http://127.0.0.1:19765). الـDashboard بتقرأ محليًا من Application ومش محتاجة API server. لو احتجت تعرض FastAPI أوقف Streamlit بـCtrl+C وشغّل الأمر ده في نفس الـTerminal عشان يستخدم نفس النسخة.

```zsh
env -u XFETCH_API_KEY .venv/bin/python -m targetforge_x.cli serve-api --host 127.0.0.1 --port 19766
```

افتح [Health](http://127.0.0.1:19766/health) أو [Graph JSON](http://127.0.0.1:19766/api/v1/investigations/inv_d8ed12dd86e8/graph). استخدم GET للقراءة فقط. سيب روابط المصادر الخارجية مقفولة.

## سيناريو العرض

| الخطوة | اعمل إيه | اتكلم عن إيه |
|---|---|---|
| 1 | افتح Overview | الصفحة بتقرأ SQLite. آخر رصيد مسجّل 937، والاستهلاك التاريخي 42 في طلبين. |
| 2 | من Selected investigation اختار `@jack · Full · dd86e8` | لو فتحت New Investigation بالصدفة استخدم Open stored فقط. التصفح ما بيعملش جمع. |
| 3 | راجع Investigation Details وتأكد من الـID الكامل | `FULL_LIVE_SUCCESS` وصف تاريخي. المطلوب 10، واللي اتخزّن 10 من أول 20 صف في استجابة الـtimeline. حساب واحد و27 تفاعل ودليلين. |
| 4 | افتح Profile & Posts واختار Posts ثم Repost of quote | 5 Reposts وQuote واحدة و4 Reposts of quotes، و0 Original و0 Reply. كده فيه 9 reposts و5 quotes لو عدّينا التداخل. صاحب الـtimeline ممكن يعيد نشر كلام شخص تاني. |
| 5 | افتح Corrected Graph واضغط على @jack. اختار authored للـpost المنتهي بـ239710 وافتح Expand details | 27 node و27 edge. راجع Attribution notes وEvidence IDs. قارن Original وComparison. الـ12 mentions القديمة اتحوّلت لـ9 reposts و3 mentions جوه النص المُعاد نشره. الـplaceholder مجرد مرجع. |
| 6 | اعرض Content Intelligence | التوقيت UTC وتكرارات الكلمات والـmentions محسوبة بقواعد معلومة. مفيش استنتاج صداقة أو انتماء. |
| 7 | اعرض Findings & Exposure | OBSERVATION واحدة على بيانات عامة. مفيش POTENTIAL_EXPOSURE أو CONFIRMED_FINDING. مطلوب مراجعة بشرية. |
| 8 | اضغط Re-verify stored evidence في Evidence & Provenance | متوقع 2/2. فرّق بين سلامة البايتات، واكتمال المراجع، ودقة الوسيط، والتحقق الخارجي المستقل. آخر نقطتين مايتثبتوش بالـhash. |
| 9 | من Reports & Export نزّل PDF موجود بعلامة Corrected | أحدث نسخة وقت المراجعة `rep_a3fc386b2944`. النسخة Original أقدم من طبقة التصحيح. الـJSON وCSV ZIP وEvidence Bundle متاحين. متضغطش Generate أثناء العرض. |

## لو واجهت مشكلة

- لو الـport محجوز اختار port فاضي وغيّره في الرابط. ماتوقفش process تانية.
- لو البيانات مش موجودة راجع مكان الـrepo ومسارات النسخة المطبوعة. وقف لو الأدلة ناقصة أو التحقق فشل وارجع للنسخة المحفوظة من غير تعديل الـhashes.
- لو المكتبات ناقصة جهّز البيئة من requirements.txt قبل العرض على جهاز مُجهّز. جرّب الـpreflight تاني. لو الدليل صحيح لكن مجلد التصدير read-only، استخدم النسخ الموجودة وافحص صلاحيات نسخة العرض.
- لو الـgraph صغير اضغط Fit graph أو اختار العنصر من قائمة التفاصيل. الجداول الكبيرة بتتمرّر داخل الإطار.
- عند الانتهاء استخدم Ctrl+C واقفل الـTerminal. نسخة العرض والـdownloads فيها بيانات حقيقية. احفظها محليًا في مكان محمي واتبع سياسة المشروع للاحتفاظ بالملفات.

## سجل التحقق

على Python 3.12.16 وStreamlit 1.68.0 وFastAPI 0.168.1 عدّى 230 اختبار من غير فشل أو skip، مع تحذير Starlette واحد عن httpx في TestClient. Ruff وcompileall نجحوا. اتفحصت الصفحات التسعة في Chrome headless بعرض 1440 و390 بكسل، و12 download طابقوا ملفاتهم. اتفحصت 3 نسخ تقارير و6 ZIP. اختبارات الـfixtures معزولة عن بيانات العرض. اختبار الـgraph الكثيف فحص البيانات والـIDs من غير قياس أداء الرسم في المتصفح.
