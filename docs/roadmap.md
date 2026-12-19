# نقشهٔ راه ChartFinanceMT5

**تاریخ بررسی** ۱۸ نوامبر ۲۰۲۶  
**محیط هدف** ویندوز ۶۴ بیتی، مرورگر و ترمینال MetaTrader 5 روی یک دستگاه، یک کاربر و یک حساب فعال در هر اجرا

## ۱. محصولی که می‌سازیم

ChartFinanceMT5 یک برنامهٔ وب محلی برای نمایش دادهٔ بروکر، نوشتن اندیکاتور و استراتژی، Replay، بک‌تست و ارسال سفارش به MT5 است. گردش کار این است که نماد و تایم‌فریم را انتخاب کنید، اندیکاتور را در ویرایشگر بنویسید، نمودار و سیگنال را روی چارت ببینید، چند استراتژی یا مجموعه پارامتر را روی دادهٔ یکسان مقایسه کنید و سپس همان نسخهٔ مشخص را روی حساب Demo و در صورت فعال‌سازی صریح روی حساب Live اجرا کنید.

- **تحلیل** چند چارت در یک فضای کاری، تغییر نوع نمایش، مقایسهٔ نمادها، همگام‌سازی اختیاری نشانگر، پنل اندیکاتور، ترسیم و ذخیرهٔ چیدمان.
- **توسعه** ویرایشگر کد با نمونهٔ شروع، پارامترهای قابل تغییر، نمایش خطا با شمارهٔ خط، پیش‌نمایش و نسخه‌های قابل بازگشت.
- **آزمایش** بازپخش، بک‌تست کندلی و سپس تیکی، گزارش معاملات، مقایسهٔ نتایج و باز کردن هر معامله روی چارت.
- **اجرا** سفارش دستی از وب و اجرای خودکار سیگنال یک نسخهٔ فعال‌شده، با گزارش وضعیت واقعی سفارش و معامله. برای هر سیگنال می‌توان نمایش، هشدار یا یک سیاست اجرای خودکار تعریف کرد.

مسیر معامله `Browser → local Python service → local MT5 → broker` است. Python Integration از IPC ترمینال استفاده می‌کند. این طرح به EA، Webhook عمومی یا سرویس ابری وابسته نیست. ترمینال برای دادهٔ تازه و اجرای سفارش به اتصال بروکر وابسته است. تاریخچهٔ ذخیره‌شده، ویرایش و بک‌تست با قطع بروکر قابل استفاده می‌مانند. [MetaQuotes Python Integration](https://www.mql5.com/en/docs/python_metatrader5)

## ۲. الگوهای OpenChart و انتخاب ابزارها

OpenChart در `D:/Programming/OpenChart` روی commit `6e2ee856904e518e8483f001861e335281bc1c4d` بررسی شد. checkout تغییرات ثبت‌نشده هم داشت. شاهدهای جدول فایل‌های محلی و مستندات آن‌اند. Tea در Git tree به `f3a0507376fc22aea36ddaf9c2f699d7fb8b5a75` پین شده بود.

| الگوی قابل استفاده | شاهد محلی نسبت به ریشهٔ OpenChart | طرح ChartFinanceMT5 |
|---|---|---|
| Dashboard چندچارتی، پنل‌ها، چیدمان و اتصال crosshair | `docs/architecture/chart.md:23` و `common/chart-core/` | هر چارت تنظیم و محور خودش را دارد. چارت‌های هم‌گروه زمان یا نماد را طبق تنظیم کاربر همگام می‌کنند. |
| یک منبع برای چند سری، لغو اشتراک و صفحه‌بندی | `docs/architecture/feeds.md` و `docs/architecture/chart.md:159` | کندل و حجم یک کانال مشترک دارند. چارت و موتور سیگنال از یک قرارداد داده استفاده می‌کنند. |
| snapshot اندیکاتور، پارامترهای نمونه و خروجی overlay یا pane | `docs/architecture/chart.md:23` و `docs/architecture/tea.md:984` | Draft، پیش‌نمایش و Revision مستقل. نسخهٔ متصل به چارت یا اجرای خودکار با اقدام مشخص تغییر می‌کند. |
| diagnostics و جدایی شبیه‌ساز معاملات از محاسبهٔ اسکریپت | `docs/architecture/tea-language-server.md` و `vendor/tea/docs/strategy.md:74` | ویرایشگر خطای ساختاریافته می‌گیرد. اندیکاتور، تصمیم معامله و مدل اجرای سفارش قراردادهای جدا دارند. |

یک UI مستقل بسازید و OpenChart را مرجع رفتار و گردش کار بگیرید. فایل‌های JS، Workerهای Monaco و فونت‌های مورد نیاز را همراه build محلی عرضه کنید. نسخهٔ بررسی‌شده میزبان Electron و chart-core اختصاصی دارد. فایل `LICENSE` آن Apache 2.0 اصلاح‌شده با بندهای چندمستأجری و حفظ لوگو و حق‌نشر در صورت استفاده از فرانت‌اند است. Tea یک submodule مستقل است و manifest آن `MIT` و `private: true` دارد. در صورت انتخاب Tea، build و مجوز همان revision و وابستگی‌های آن را بررسی کنید. [OpenChart در commit بررسی‌شده](https://github.com/longsurf-ai/openchart/tree/6e2ee856904e518e8483f001861e335281bc1c4d) · [Tea در revision بررسی‌شده](https://github.com/longsurf-ai/tea/tree/f3a0507376fc22aea36ddaf9c2f699d7fb8b5a75)

| قسمت | انتخاب پیشنهادی | دلیل و محدوده |
|---|---|---|
| مرورگر | React، TypeScript، Vite، TanStack Query و CSS Grid | UI ماژولار، کش تاریخچه و چیدمان قابل ذخیره. state تعامل فوری نزدیک خود چارت می‌ماند. |
| چارت قیمت | TradingView Lightweight Charts 5.x، نسخهٔ مرجع 5.3.0 | کندل، OHLC Bar، خط، Area، Baseline، Histogram، pane و marker. داده و اندیکاتور را برنامه تأمین می‌کند. متن `NOTICE` و لینک TradingView در رابط درج شود. [مستندات و attribution](https://tradingview.github.io/lightweight-charts/docs#license-and-attribution) · [نمونه‌ها](https://tradingview.github.io/lightweight-charts/examples) · [نسخهٔ 5.3.0](https://github.com/tradingview/lightweight-charts/releases/tag/v5.3.0) |
| نمودار گزارش | ابتدا Lightweight Charts و جدول، سپس Apache ECharts در صورت نیاز | ECharts برای heatmap، histogram توزیع و scatter پارامترها. صفحهٔ گزارش کتابخانه را هنگام نیاز بار کند. [قابلیت‌ها](https://echarts.apache.org/en/feature.html) · [مجوز Apache ECharts](https://github.com/apache/echarts/blob/master/LICENSE) |
| گزینهٔ چارت آمادهٔ پیشرفته | TradingView Advanced Charts | شرایط رسمی عرضه برای شرکت‌ها و اپلیکیشن‌های عمومی است. برای طرح شخصی محلی Lightweight Charts انتخاب شده است. [شرایط عرضه](https://www.tradingview.com/free-charting-libraries/) |
| کد و موتور | Monaco Editor، Python 3.12 x64، NumPy در توابع لازم | یک زبان برای SDK اندیکاتور و استراتژی، بک‌تست و اتصال MT5. خطا از سرور به Monaco منتقل می‌شود. تکمیل هوشمند Python می‌تواند بعداً با LSP اضافه شود. [Monaco Editor](https://microsoft.github.io/monaco-editor/) |
| سرویس لوکال | FastAPI، Pydantic، Uvicorn، HTTP و WebSocket | HTTP برای تاریخچه و عملیات پایدار، WebSocket برای تغییرات. نسخهٔ اجراشده build فرانت‌اند را از همان origin سرو می‌کند. [FastAPI WebSockets](https://fastapi.tiangolo.com/advanced/websockets/) |
| داده | SQLite محلی، migration، WAL و یک مسیر نوشتن | برای محیط تک‌دستگاه، تنظیمات، کندل، نسخهٔ کد و دفتر سفارش در یک پایگاه. تیک بزرگ در صورت نیاز با دسته‌بندی و خروجی Parquet نگهداری شود. [SQLite WAL](https://sqlite.org/wal.html) |

**Quix Studio.** در HTML مسیر درخواستی که از محیط ویندوز با HTTP 200 دریافت شد، `Finance Charts` به‌عنوان دسته دیده شد. محتوای نمونه‌ها، رفتار تعاملی و مجوز کد هر نمونه تأیید نشد. صفحهٔ عمومی مجوز دربارهٔ قالب‌ها توضیح می‌دهد. در فاز طراحی می‌توان همان دسته را برای ترکیب کارت گزارش، رنگ و تایپوگرافی بررسی کرد و دربارهٔ انتقال کد با توجه به مجوز همان نمونه تصمیم گرفت. [Finance Charts در Quix](https://quixstudio.net/free/components#charts) · [صفحهٔ مجوز](https://www.quixstudio.net/license)

## ۳. معماری و ساختار پروژه

```mermaid
flowchart LR
    UI[Browser: charts, editor, reports and trading] <-->|HTTP and WebSocket| API[Local FastAPI]
    API <--> DB[(SQLite)]
    API --> DATA[Market data service]
    API --> JOB[Script runner and backtest worker]
    DATA --> DB
    DATA --> JOB
    JOB -->|Plots and signals| API
    JOB -->|Signal| POLICY[Strategy policy and order gateway]
    API -->|Manual order intent| POLICY
    POLICY <--> DB
    DATA --> MT[Single MT5 adapter worker]
    POLICY --> MT
    MT <-->|Local IPC| TERMINAL[Windows MT5 terminal]
    TERMINAL <-->|Market data and execution| BROKER[Broker]
```

```text
ChartFinanceMT5/
  web/src/features/          workspace, chart, editor, backtests, trading
  backend/chartfinance/      api, market, scripts, strategy, backtest, trading, storage
  backend/chartfinance/mt5/  adapter, connection, mapping, reconciliation
  backend/migrations/        SQLite schema changes
  examples/                 sample indicators and strategies
  tests/                    unit, integration, fixtures, browser
  scripts/                  check, dev, start, backup
```

- **مالک اتصال MT5** یک worker بومی Windows در نشست کاربر ترمینال است. تماس‌های binding از یک صف سریالی عبور کنند. درخواست‌های بزرگ تاریخچه را قطعه‌بندی کنید تا عملیات معامله و سلامت اتصال پشت تاریخچه معطل نشوند. watchdog تماس متوقف‌شده را ناسالم اعلام کند. پس از بازیابی سفارش‌های در حال ارسال تطبیق داده شوند. صرف اجرای چند worker سرور نباید چند مالک MT5 یا چند اجراکنندهٔ سفارش بسازد.
- **مالک محاسبه** worker جداگانه‌ای است که دادهٔ محدود، revision کد و پارامترها را می‌گیرد. Replay، بک‌تست و اجرای زنده همان توابع اندیکاتور و استراتژی را فراخوانی می‌کنند. بک‌تست از snapshot تاریخچه می‌خواند.
- **مالک اجرا** دروازهٔ سفارش است. سفارش دستی و خودکار از همان اعتبارسنج و دفتر سفارش عبور می‌کنند. با بستن تب، استراتژی فعال تا زمانی که سرویس و ترمینال سالم‌اند ادامه دارد.
- **دادهٔ محلی** در مسیری مانند `%LOCALAPPDATA%/ChartFinanceMT5/` ذخیره شود. SQLite مالک workspace، کد و رخداد معامله است. لاگ چرخشی در `logs/` قرار می‌گیرد. برای بکاپ در حال اجرا از Online Backup API استفاده کنید. فایل دیتابیس روی دیسک محلی قرار گیرد. [SQLite Online Backup](https://sqlite.org/backup.html) · [SQLite WAL](https://sqlite.org/wal.html)

## ۴. قرارداد داده و ارتباط مرورگر

| داده | فیلدها و کلیدهای اصلی |
|---|---|
| `connection` و `instrument` | `connection_key` برای محیط/سرور بروکر، شناسهٔ حساب فعال در وضعیت داخلی، `symbol` دقیق شامل پسوند، `digits`, `point`, `tick_size`, `contract_size`، حجم کمینه/بیشینه/گام، execution/filling و ارزها. تاریخچهٔ دو محیط مستقل می‌ماند. |
| `bar` | `(connection_key, symbol, timeframe, open_time_utc)` کلید یکتا، OHLC، `tick_volume`, `real_volume`, `spread_points`, `is_closed`, `revision` و زمان دریافت. |
| `tick` و پوشش | `source`, `symbol`, `time_msc`, `bid`, `ask`, `last`, `volume`, `volume_real`, `flags` و ترتیب پایدار در بخش ذخیره‌شده. پوشش و خلأ هر بازه ثبت شود. |
| فضای کاری | `workspace`, `chart_layout`, `drawing`, `script`, `script_revision`, `script_attachment`. مختصات ترسیم زمان/قیمت، پارامترهای نمونه و revision برای تشخیص تغییر هم‌زمان. |
| اجرا و آزمایش | `dataset_snapshot`, `backtest_run`, `strategy_deployment`, `signal_event`, `order_intent`, `order_attempt`, `broker_order`, `broker_deal`, `position_snapshot`, `audit_event`. هر سیگنال، درخواست، سفارش و deal هویت و زمان مستقل دارد. |

**تاریخچه.** ابتدا `symbols_get()` و `symbol_info()`، سپس در صورت لزوم `symbol_select()` و خواندن `copy_rates_range()` در قطعه‌های محدود. قرارداد برنامه `[from, to)` است. حد بالا در adapter فیلتر شود، چون فراخوانی MT5 زمان انتها را هم شامل می‌شود. کندل‌ها صعودی، یکتا و در UTC باشند. ثانیهٔ Unix برای کندل در چارت، میلی‌ثانیه برای تیک و تبدیل منطقهٔ زمانی در برچسب نمایش. نوع حجم در رابط روشن باشد. در تاریخچهٔ ناکافی، `Max. bars in chart` ترمینال، موجودی بروکر و ابتدا/انتهای پوشش را نشان دهید. [بازهٔ کندل‌ها](https://www.mql5.com/en/docs/python_metatrader5/mt5copyratesrange_py) · [UTC و محدودیت تاریخچه](https://www.mql5.com/en/docs/python_metatrader5/mt5copyratesfrom_py) · [زمان در چارت](https://tradingview.github.io/lightweight-charts/docs/api/type-aliases/UTCTimestamp)

**جریان زنده.** یک polling مشترک برای هر نماد و تایم‌فریم فعال. ابتدا کندل جاری و چند رکورد آخر با `copy_rates_from_pos()` خوانده شود. موقعیت صفر جاری است. با مشاهدهٔ کندل بعدی، بسته شدن قبلی را قطعی کنید و `bar.closed` را برای کلید منطقی هر کندل یک بار ثبت کنید. اصلاح تاریخچه با `bar.corrected` می‌رسد و دوباره سفارش نمی‌سازد. نبود تیک در تعطیلی یا کم‌معاملگی از قطع ترمینال متمایز باشد. پس از reconnect شکاف را پر و snapshot منتشر کنید. سیگنال عقب‌افتاده فقط در تاریخچه/تحلیل دیده شود. [موقعیت کندل صفر](https://www.mql5.com/en/docs/python_metatrader5/mt5copyratesfrompos_py)

**تیک و کیفیت.** در فاز تیک، از `copy_ticks_range()` با بازهٔ هم‌پوشان استفاده کنید. چند تیک می‌توانند `time_msc` مشترک داشته باشند. ترتیب، محتوای کامل و تعداد وقوع در بازهٔ هم‌پوشان حفظ شود. اگر تطبیق مبهم بود آن بخش را پوشش نامطمئن علامت بزنید. کندل خالی آخر هفته تولید نکنید. تایم‌فریم ساخته‌شده با تقویم مشخص و برچسب `derived` ذخیره شود. [تیک‌های MT5 و نمونهٔ زمان مشترک](https://www.mql5.com/en/docs/python_metatrader5/mt5copyticksrange_py)

| مسیر پیشنهادی | قرارداد |
|---|---|
| `GET /api/v1/status` و `GET /api/v1/symbols` | اتصال ترمینال و بروکر، نوع حساب با شناسهٔ ماسک‌شده، حالت اجرا، تازگی داده، جست‌وجو و انتخاب نماد. |
| `GET /api/v1/bars?symbol=…&timeframe=…&from=…&to=…` | کندل مرتب، `next_cursor`, `coverage` و watermark. ابتدا پنجرهٔ اخیر و هنگام پیمایش صفحه‌های قبل. |
| `WS /api/v1/stream` | `subscribe` و `unsubscribe` بر حسب نماد/تایم‌فریم. envelope شامل `type`, `stream_id`, `seq`, `emitted_at_utc` و `payload`. رویداد اتصال، کندل، plot، سیگنال، پیشرفت بک‌تست و سفارش. |
| `PUT /api/v1/scripts/{id}/draft`، `POST /api/v1/scripts/{id}/validate` و `POST /api/v1/scripts/{id}/revisions` | diagnostics شامل `line`, `column` و `severity`، و ساخت snapshot تغییرناپذیر. `POST /api/v1/previews` خروجی را به revision یا hash پیش‌نویس وصل کند. |
| `POST /api/v1/backtests`، `GET /api/v1/backtests/{id}` و `POST /api/v1/backtests/{id}/cancel` | شناسهٔ job، progress، خطا، لغو، گزارش و معاملات صفحه‌بندی‌شده. |
| `POST /api/v1/trade/previews`، `POST /api/v1/trade/intents` و `GET /api/v1/trade/intents/{id}` | پیش‌نمایش مهلت‌دار، submit با `Idempotency-Key`، پاسخ با شناسهٔ محلی و پیگیری نتیجه. |
| `POST /api/v1/deployments`، `POST /api/v1/deployments/{id}/arm` و `POST /api/v1/trade/disarm` | اتصال revision و پارامترها به نماد/حساب/محیط، فعال‌سازی و توقف ایجاد سفارش تازه. |

snapshot و watermark هماهنگ بگیرید و تغییرات بعد از watermark را از همان جریان اعمال کنید. اگر `seq` پرید، `stream_id` عوض شد یا replay موجود نبود، snapshot تازه بگیرید. کندل باز برای مصرف‌کنندهٔ کند قابل ادغام است. سفارش و سیگنال از دفتر پایدار قابل بازیابی باشند. پاسخ خطا `code`, `message`, `details` و `correlation_id` داشته باشد و `last_error` و `retcode` در تشخیص خطا متمایز باشند.

## ۵. چارت، ویرایشگر و SDK اسکریپت

**فضای تحلیل.** بالای صفحه نماد، تایم‌فریم، نوع چارت، Indicators، Replay و وضعیت اتصال قرار بگیرد. فضای مرکزی شبکهٔ چارت و پایین یا کنار صفحه تب‌های Editor، Backtests، Signals و Orders باشد. حالت حساب و اجرا در چارت و پنل سفارش دیده شود. در UI فارسی جهت منوها RTL و قیمت، کد، دادهٔ عددی و محور زمان LTR باشند.

| ترتیب | قابلیت و تعریف رفتار |
|---|---|
| نخستین چارت | کندل، Bar، Line و Area، قیمت و حجم، crosshair و OHLC، zoom/pan، fit و دنبال‌کردن آخرین کندل. صفحه‌بندی تاریخچه موقعیت دید را حفظ کند. |
| فضای تحلیل | چیدمان ۱، ۲ و ۴ چارت، resize و maximize، watchlist، ذخیرهٔ workspace، همگام‌سازی اختیاری زمان/crosshair یا نماد، مقایسهٔ بازده با مبنای درصدی مشترک و محور لگاریتمی در سری مناسب. |
| اندیکاتور و ترسیم | overlay قیمت، pane جدا، خروجی‌های چندگانه، حجم، marker سیگنال و fill، خط افقی و trendline با ویرایش، قفل و حذف. |
| نمایش تخصصی | Heikin-Ashi و سپس Renko و Volume Profile در صورت نیاز. سری مصنوعی برچسب نمایشی دارد و موتور سفارش و بک‌تست قیمت بازار را مصرف می‌کند. Volume Profile ساخته‌شده از کندل با برچسب تقریبی نشان داده شود. |
| تحلیل بک‌تست | Equity، Drawdown، توزیع بازده، heatmap پارامترها و جدول معاملات. انتخاب معامله، چارت را به زمان ورود/خروج ببرد. مقایسهٔ Equity روی بازه و مبنای یکسان باشد. |

از `setData` برای بارگذاری اولیه و بازسازی، و از `update` برای کندل آخر یا جدید استفاده کنید. اصلاح رکورد قدیمی با به‌روزرسانی تاریخی پشتیبانی‌شده یا بازسازی کنترل‌شده انجام شود. همگام‌سازی با زمان UTC و شناسهٔ چارت فرستنده از بازپخش حلقه‌ای جلوگیری کند. چارت گیرنده ممکن است آن زمان را در پوشش خود نداشته باشد. [بارگذاری و به‌روزرسانی](https://tradingview.github.io/lightweight-charts/docs#setting-and-updating-a-data) · [Panes](https://tradingview.github.io/lightweight-charts/examples/panes/multiple-panes) · [Primitive](https://tradingview.github.io/lightweight-charts/docs/plugins/intro) · [صفحه‌بندی تاریخچه](https://tradingview.github.io/lightweight-charts/examples/data/infinite-history)

**قرارداد SDK.** هر اسکریپت یک manifest شامل `kind`, `sdk_version`, `parameters`, `warmup_bars`, `inputs` و `outputs` دارد. موتور `on_bar(ctx)` را فراخوانی می‌کند. اندیکاتور `plot`, `histogram`, `line`, `marker` یا `signal` می‌دهد. استراتژی با اندیکاتور، آخرین وضعیت پرتفو و دادهٔ در دسترس تا لحظهٔ جاری یک `Signal` یا `OrderIntent` پیشنهادی می‌سازد. `ctx` زمان موتور، سری‌ها تا اندیس جاری و پارامترها را می‌دهد. دادهٔ warmup قبل از شروع بازه فقط برای آماده‌سازی وضعیت است. خروجی نامعتبر به مقدار گمشده تبدیل می‌شود و قیمت یا اندازهٔ نامعتبر برای سفارش رد می‌شود. مرحلهٔ تکمیلی `on_tick(ctx)` و نمونه‌برداری چندتایم‌فریمی بر مبنای آخرین کندل بستهٔ آن تایم‌فریم را اضافه می‌کند.

نمونهٔ پیشنهادی برای سطح API، با شبه‌کد نزدیک به Python:

```python
META = indicator(title="SMA example", overlay=True, parameters={"length": Int(20, min=2)})

def on_bar(ctx):
    length = ctx.parameters.length
    if ctx.bars.count < length:
        return None
    return Plot(id="sma", value=mean(ctx.close.last(length)))
```

SMA و EMA را با fixture عددی معلوم بسازید و بعد RSI و MACD را اضافه کنید. یک استراتژی نمونهٔ تقاطع دو EMA برای کنترل warmup، سیگنال، سفارش و گزارش کافی است. این مثال برای آزمون رفتار موتور است. سیگنال شامل نماد، تایم‌فریم، `deployment_id`، revision، زمان رویداد، نوع، دلیل و کلید یکتا است. در MVP بر اساس close یک بار در هر کندل ارزیابی کنید. پیش‌نمایش روی کندل باز با وضعیت provisional مشخص باشد.

**چرخهٔ ویرایش.** `New → Draft → Validate → Preview → Save revision → Attach/Backtest → Deploy`. diagnostics خط و ستون به Monaco برگردد. revision شامل hash منبع، وابستگی‌های تأییدشده و نسخهٔ SDK باشد. پیش‌نمایش از Draft و استراتژی فعال از revision ذخیره‌شده خوانده شود. برای جابه‌جایی revision فعال، نسخهٔ تازه را گرم کنید و با اقدام مشخص در مرز کندل جایگزین کنید. برای چند نمونه از یک اسکریپت، پارامتر و state هر نمونه مستقل باشد.

**اجرای کد.** MVP برای کد نوشته‌شده یا بررسی‌شده توسط مالک دستگاه است. Preview و Backtest در فرایند جدا با timeout، سقف خروجی، صف محدود و امکان kill اجرا شوند. پیام‌های ساختاریافته و سقف منابع داشته باشند. کلید حساب، session و handle به worker تزریق نشود. فرایند جدا به‌تنهایی دسترسی فایل و شبکهٔ Python را محدود نمی‌کند. پیش از ارائهٔ اجرای کد دانلودی، محدودسازی سیستم‌عامل با هویت جدا و ACL، محدودیت شبکه و منابع، یا یک DSL محدود لازم است.

**Tea و اندیکاتور بومی MT5.** اگر نحو نزدیک Pine اولویت دارد، Tea را با چند اسکریپت واقعی روی دادهٔ MT5 ارزیابی کنید. build/runtime، هزینهٔ نگهداری، سازگاری Pine و تبدیل خروجی به قرارداد چارت را بسنجید. برای نمایش یک اندیکاتور آمادهٔ `.mq5` یا `.ex5`، API Python مستند `iCustom` و `CopyBuffer` ندارد. یک توسعهٔ جدا می‌تواند از EA یا اسکریپت MQL5 برای خواندن buffer همان اندیکاتور استفاده کند. [سازگاری Tea در revision بررسی‌شده](https://github.com/longsurf-ai/tea/blob/f3a0507376fc22aea36ddaf9c2f699d7fb8b5a75/docs/reference/pine-compatibility.md) · [API Python](https://www.mql5.com/en/docs/python_metatrader5) · [iCustom](https://www.mql5.com/en/docs/indicators/icustom) · [CopyBuffer](https://www.mql5.com/en/docs/series/copybuffer)

## ۶. Replay، بک‌تست و مقایسهٔ استراتژی‌ها

1. **Snapshot داده.** نماد/بروکر، بازه، تایم‌فریم، تاریخ دریافت، پوشش، هش محتوای داده و اطلاعات ابزار را ثبت کنید. snapshot باید نسخهٔ واقعی داده را قابل بازیابی کند. چند استراتژی و sweep پارامتر با داده، بازه، سرمایهٔ اولیه، ارز حساب، هزینه و مدل fill یکسان در یک گروه اجرا شوند. دادهٔ warmup قبل از پنجرهٔ گزارش باشد.
2. **چرخهٔ موتور.** رویدادها را به ترتیب زمانی پردازش کنید. وضعیت و سفارش‌های باز در شروع هر آزمایش از صفر ساخته شوند. در بک‌تست کندلی، سیگنال پایان کندل پس از close ساخته شود و Market در اولین قیمت قابل اجرای کندل بعد شبیه‌سازی شود. رکورد signal time، submitted time، fill time و fill price جدا باشد. تغییر اطلاعات آینده در fixture نباید خروجی گذشته را عوض کند.
3. **قیمت و هزینه.** قیمت شبیه‌سازی به سمت معامله وابسته است. وقتی تیک واقعی در دسترس است خرید از Ask و فروش از Bid با فرض اجرای ثبت‌شده مدل شود. در حالت OHLC، نوع قیمت سری بروکر را ثبت و برای ساخت سمت دیگر از spread ثبت‌شده یا فرض صریح استفاده کنید. commission، swap، slippage و نرخ تبدیل به ارز حساب هرجا لازم است یا مدل شوند یا پوشش ناقص در گزارش بیاید. قیمت وسط، Bid یا Last را بدون ثبت مدل با هم مخلوط نکنید. [نحوهٔ قیمت و تیک در MT5](https://www.metatrader5.com/en/terminal/help/algotrading/tick_generation)
4. **Stop و Limit.** OHLC ترتیب لمس SL و TP در یک کندل را معلوم نمی‌کند. قانون پیش‌فرض محافظه‌کارانه مثل اجرای سناریوی بدتر را به‌صورت ثابت و قابل مشاهده اعمال کنید و شمار موارد مبهم را گزارش دهید. در gap، اجرای stop در اولین قیمت قابل‌دسترس مدل شود. نوع تیک واقعی، تولیدشده یا پوشش ناقص ثبت شود. در حالت strict و نبود پوشش کافی، اجرای تیکی با خطای پوشش متوقف شود. [مدل تیک واقعی و تولیدشده](https://www.metatrader5.com/en/terminal/help/algotrading/tick_generation)
5. **Replay.** play/pause، سرعت، step و reset از snapshot اجرا شوند. بخش آیندهٔ چارت، محور اندیکاتور و markerها به همان playhead محدود شود. seek به گذشته state را از چک‌پوینت سازگار یا ابتدای اجرا بازسازی کند. Replay و بک‌تست فقط به شبیه‌ساز سفارش وصل شوند.
6. **گزارش.** Equity بر پایهٔ mark-to-market، افت بیشینه از قلهٔ قبلی Equity، بازده خالص، هزینه‌ها، تعداد معاملات بسته، درصد برد و Profit Factor را محاسبه کنید. Profit Factor برابر مجموع سود معاملات بر قدرمطلق مجموع زیان است و حالت مخرج صفر باید صریح نمایش داده شود. همراه گزارش، معاملات، snapshot، revision، نسخهٔ موتور، مدل fill، seed در صورت وجود تصادف و فرض‌های هزینه را ذخیره کنید. CSV معاملات و JSON تنظیمات/متریک‌ها برای بازتولید کافی باشند. معیارهایی مانند Sharpe پس از تعریف فرکانس نمونه‌برداری و سالانه‌سازی اضافه شوند.
7. **اعتبارسنجی.** یک بخش بهینه‌سازی و یک بازهٔ جلوتر برای ارزیابی نگه دارید. نتیجهٔ دادهٔ خارج از نمونه همراه نتایج تنظیم پارامتر گزارش شود. بک‌تست تیکی و کندلی دو مدل مستقل‌اند و برابری fill فرض نمی‌شود. استراتژی‌های Demo را با سیگنال، quote و fill واقعی مقایسه کنید. نمونهٔ MQL5 اختیاری می‌تواند قوانین یک استراتژی مشخص را به EA مستقل منتقل و در Strategy Tester مرجع مقایسه بسازد. Tester برای EA و اندیکاتور بومی کاربرد دارد و `WebRequest` در Tester در دسترس نیست. [MT5 Strategy Tester](https://www.metatrader5.com/en/terminal/help/algotrading/testing) · [محدودیت WebRequest](https://www.mql5.com/en/docs/network/webrequest)

**تفاوت زمان اجرا.** در Demo/Live سیگنال پس از تأیید close به دروازهٔ معامله می‌رسد. فاصلهٔ polling، تأخیر و quote قابل اجرا می‌تواند باعث فاصله با Open کندل بعدی بک‌تست شود. هر دو زمان و قیمت باید در گزارش قابل مقایسه باشند. استراتژی با بازشدن چارت یا reconnect نباید تاریخچهٔ warmup را به سفارش تبدیل کند.

## ۷. سفارش مستقیم و اجرای خودکار

| حالت | رفتار قابل مشاهده و مسیر اجرا |
|---|---|
| `Research` | نمودار، پیش‌نمایش، Replay و بک‌تست. درخواست سفارش واقعی مسدود است. |
| `Paper` | دادهٔ زندهٔ MT5 و سفارش/پوزیشن شبیه‌سازی‌شده در دفتر Paper. |
| `Demo` | سفارش دستی و استراتژی فعال‌شده از Python به ترمینال متصل به حساب Demo می‌روند. |
| `Live` | پس از تأیید حساب، revision، محدودهٔ مجاز و فعال‌سازی صریح، سفارش از همان دروازه به حساب واقعی می‌رود. شروع برنامه و تغییر حساب وضعیت را Disarmed می‌کنند. |

### از سیگنال یا فرم تا نتیجهٔ بروکر

1. **ساخت درخواست.** فرم سفارش وب حساب/نماد، Buy یا Sell، نوع، حجم lots، SL/TP و در صورت پشتیبانی قیمت سفارش را می‌گیرد. برای سفارش دستی ابتدا quote و مشخصات، هزینه/مارجین تخمینی و خلاصهٔ مهلت‌دار نمایش داده شود. سفارش خودکار از revision و پارامترهای ثابت با allowlist و سیاست ثبت‌شده می‌آید. حداقل دامنهٔ Demo، Market Buy/Sell، بستن و مشاهدهٔ وضعیت است. Pending، لغو، اصلاح SL/TP و بستن جزئی را بعد از آزمون چرخهٔ پایه اضافه کنید.
2. **پیش‌بررسی اتصال.** `terminal_info()` و `account_info()` را با session جاری و حساب مورد انتظار تطبیق دهید. وضعیت اتصال، `trade_allowed`, `tradeapi_disabled`, `trade_expert` و Demo/Live را بررسی کنید. هنگام تست فقط‌خواندنی گزینهٔ منع Python خارجی فعال بماند. هنگام ورود به فاز Demo گزینهٔ `Disable automated trading through the external Python API` طبق تنظیم ترمینال و روی حساب Demo پذیرفته‌شده تغییر کند. حسابی که وسط کار عوض می‌شود فوراً دسترسی ارسال خودکار را از دست بدهد. [تنظیمات Algo Trading](https://www.metatrader5.com/en/terminal/help/algotrading/trade_robots_indicators) · [terminal_info](https://www.mql5.com/en/docs/python_metatrader5/mt5terminalinfo_py) · [account_info](https://www.mql5.com/en/docs/python_metatrader5/mt5accountinfo_py)
3. **اعتبارسنجی سفارش.** وضوح بیشینهٔ حجم و مواجههٔ پوزیشن، تعداد سفارش، محدودیت زیان تعیین‌شده توسط کاربر، فاصلهٔ زمانی و سن سیگنال، تازگی قیمت، مجاز بودن نماد و ساعت معامله بررسی شود. حجم بر مبنای `volume_min/max/step` و قیمت بر مبنای `trade_tick_size` معتبر شود. فاصلهٔ stop/freeze از مشخصات نماد و policy fill از execution mode و filling flags تعیین شود. مارجین را برآورد و `order_check()` را اجرا کنید. در پیش‌بررسی یا صف، اعتبار سفارش پیش از ارسال دوباره بررسی شود. `order_check` اجرای نهایی را تضمین نمی‌کند. [مشخصات نماد و Filling Policy](https://www.mql5.com/en/docs/constants/environment_state/marketinfoconstants) · [order_check](https://www.mql5.com/en/docs/python_metatrader5/mt5ordercheck_py)
4. **ارسال سریالی.** درخواست نهایی و تلاش ارسال قبل از تماس IPC به‌صورت پایدار ثبت شوند. `order_send()` را با نگاشت مشخص `action`، `type` و مشخصات قیمت/حجم صدا بزنید. برای Market Execution قواعد فیلد قیمت و fill را بر اساس نوع درخواست اعمال کنید. کلید یکتای برنامه و hash بدنه کنترل کند که تکرار POST همان درخواست را برگرداند و تغییر بدنه با کلید یکسان رد شود. کلید خودکار از حساب/محیط، deployment، revision فعال و هویت سیگنال/عمل ساخته شود. ارسال با ثبت وضعیت `SUBMITTING` قبل از IPC انجام شود تا بعد از crash بتوان آن را تطبیق داد. [order_send](https://www.mql5.com/en/docs/python_metatrader5/mt5ordersend_py) · [MqlTradeRequest](https://www.mql5.com/en/docs/constants/structures/mqltraderequest)
5. **تطبیق نتیجه.** `PLACED`، `DONE_PARTIAL`، `DONE`، رد صریح و نتیجهٔ مبهم معنی متفاوت دارند. وضعیت محلی از retcode و سپس order/deal واقعی ساخته شود. شناسهٔ درخواست ترمینال، order/deal ticket و position ticket جدا ثبت شوند. `last_error()` خطای binding را می‌دهد و retcode پاسخ معامله است. در timeout یا قطع نامعلوم، وضعیت `UNKNOWN` بماند. با `orders_get()`، `positions_get()`، `history_orders_get()` و `history_deals_get()` تطبیق دهید و نتیجهٔ حل‌نشده را در UI نشان دهید. به سفارش مبهم ارسال مجدد خودکار ندهید. `magic` و `comment` برای کمک به شناسایی‌اند و جای شناسهٔ قطعی بروکر را نمی‌گیرند. [Retcodeها](https://www.mql5.com/en/docs/constants/errorswarnings/enum_trade_return_codes) · [MqlTradeResult](https://www.mql5.com/en/docs/constants/structures/mqltraderesult) · [last_error](https://www.mql5.com/en/docs/python_metatrader5/mt5lasterror_py) · [تطبیق با تاریخچهٔ Deal](https://www.mql5.com/en/docs/python_metatrader5/mt5historydealsget_py)
6. **وضعیت پوزیشن.** در Hedging بستن یا اصلاح به ticket مشخص وصل شود. در Netting یک پوزیشن برای هر نماد وجود دارد و سفارش دستی در MT5 یا برنامهٔ دیگری ممکن است همان پوزیشن را تغییر دهد. برای اتوماسیون MVP یک deployment مالک هر نماد/حساب باشد. تغییر خارجی، حجم نامنتظره یا نتیجهٔ حل‌نشده باید اجرای آن نماد را تا تطبیق متوقف کند. [Netting و Hedging](https://www.mql5.com/en/book/automation/account/account_netting_hedge)

```text
QUEUED → VALIDATING → SUBMITTING → PLACED → PARTIAL → FILLED
         ↘ REJECTED   ↘ UNKNOWN → reconciliation
PLACED / PARTIAL → CANCELED or EXPIRED, with executed quantity retained
```

تکمیل مستقیم از `SUBMITTING` و تکمیل جزئی بدون مشاهدهٔ `PLACED` ممکن است. این نمودار مسیرهای نمونه را نشان می‌دهد. در UI زمان سیگنال، ثبت درخواست، وضعیت ترمینال، حجم انجام‌شده و دلیل توقف قابل ردیابی باشند. توقف اضطراری سفارش تازه و موارد در صف را متوقف می‌کند. بستن پوزیشن و لغو سفارش بروکر عملیات مشخص با نتیجهٔ جدا هستند. سفارش در حال ارسال ممکن است بعد از توقف تکمیل شود و باید تطبیق داده شود.

### فعال‌سازی از صفحهٔ معاملات

1. در وضعیت اتصال، سرور، نماد و نوع حساب را بررسی کنید. روی Demo یک سفارش دستی و بستن آن را تا سطح order/deal و حجم باقی‌مانده دنبال کنید.
2. در بخش Deploy، revision، پارامتر، نماد، تایم‌فریم، سیاست اندازهٔ سفارش، محدودیت‌ها و مدت مجوز را انتخاب کنید. وضعیت باید تا تکمیل warmup و تطبیق سفارش‌های موجود Disarmed بماند.
3. پس از فعال‌سازی Demo، در Signals هر سیگنال را از زمان کندل تا دلیل رد یا fill پیگیری کنید. در صورت تغییر کد یا حساب، deployment تازه را با بازهٔ داده و مدل اجرای مشخص بررسی و جداگانه فعال کنید.
4. پس از قبولی معیارهای Demo، برای استفاده از Live ابتدا حالت Live و حساب مورد انتظار را انتخاب کنید. خلاصهٔ حساب، revision و محدودهٔ مجاز را در پنل تأیید ببینید. برای پایان اتوماسیون از Disarm استفاده کنید و وضعیت سفارش‌های باقی‌مانده و پوزیشن‌های باز را جداگانه مشاهده کنید.

## ۸. حفاظت از سرویس محلی و بازیابی

- Uvicorn روی `127.0.0.1` با یک instance و port ثابت اجرا شود. مسیر توسعه با proxy همان origin در Vite کار کند. برای HTTP و WebSocket، Host و Origin مجاز بررسی شوند. session محلی توکن تصادفی، عمر محدود و Cookie `HttpOnly` و `SameSite=Strict` داشته باشد. مسیرهای تغییر وضعیت CSRF token و بررسی Origin داشته باشند. port روی اینترنت یا LAN منتشر نشود. API اجرای اسکریپت، تغییر تنظیمات و معامله همگی نیازمند نشست معتبر باشند.
- راه‌انداز محلی می‌تواند با یک کد یک‌بارمصرف و کوتاه‌عمر تب اولیه را باز کند. کد در fragment آدرس به UI برسد، سریع از نوار آدرس پاک شود و با POST همان origin به session تبدیل شود. کد و Cookie وارد log نشوند. برای بازکردن دوباره پس از انقضا، راه‌انداز کد تازه بگیرد.
- پیش‌فرض `Research` و اجرای خودکار Disarmed باشد. اتصال فعال حساب در شروع، پس از reconnect و قبل از ارسال بررسی شود. مجوز ارسال Demo یا Live با هویت حساب، محیط، expiry، سیاست ریسک، نماد و revision مرتبط باشد. پس از restart، تغییر حساب، تغییر نسخه، قطع یا وضعیت مبهم ابتدا تطبیق و سپس فعال‌سازی صریح انجام شود.
- رمز حساب در کد، فایل پروژه، مرورگر و log ذخیره نشود. در فاز اول از ترمینال لاگین‌شده استفاده کنید. اگر ذخیرهٔ رمز برای راه‌اندازی ضروری شد، از Windows Credential Manager یا سازوکار مشابهِ وابسته به کاربر استفاده کنید. لاگ نمایشی حساب و دادهٔ حساس را ماسک کند. رخدادهای arm/disarm، رد، ارسال و تطبیق را با زمان UTC و `correlation_id` ثبت کنید.
- بک‌تست تعداد job هم‌زمان، سقف اندازهٔ dataset و timeout داشته باشد. poll نمایش و صف سفارش به خاطر گزارش طولانی یا worker معیوب مسدود نشوند. در قطع ارتباط، چارت آخرین داده و زمان آن را نمایش دهد و ارسال جدید متوقف باشد. زمان آخرین quote و سلامت ترمینال جداگانه اندازه‌گیری شوند.
- بازیابی شامل بکاپ SQLite، migration نسخه‌دار، تست restore و شروع در Research است. پس از restore تاریخچهٔ سفارش با MT5 تطبیق داده شود. برای ادامهٔ کار خودکار، دستگاه باید بیدار، سرویس بالا و ترمینال در نشست ویندوز قابل دسترس باشد. راه‌اندازی در logon پس از قبولی تست همان نشست فعال شود.

### پایش

در صفحهٔ وضعیت و لاگ ساختاریافته، تعداد شکاف‌های بازار، آخرین کندل و تیک، مدت polling، عمق صف، زمان سیگنال تا ارسال، retcode، آخرین sync سفارش و اتصال ترمینال را ثبت کنید. برای هر اجرای بک‌تست زمان اجرا، تعداد کندل/تیک، مدل fill و حجم خروجی قابل مشاهده باشد. در خطاهای متوالی، دلیل توقف و اقدام لازم برای برقراری اتصال یا تطبیق را نمایش دهید.

## ۹. مراحل اجرا و شرط پایان هر مرحله

هر مرحله با یک سناریوی کامل قابل مشاهده پایان می‌یابد. ابتدا مسیر تک‌نماد و یک تایم‌فریم را از ابتدا تا انتها ببندید. سپس قابلیت‌های چندچارت، تیک و خودکارسازی را بر همان قراردادها بسازید.

| مرحله | ترتیب کار | خروجی و شرط پذیرش |
|---|---|---|
| **۰. بررسی اتصال فقط‌خواندنی** | حساب Demo، terminal/build، مسیر executable، Python x64، wheel نصب‌شده و نام دقیق نماد را ثبت کنید. نمونهٔ پایین را در همان نشست اجرا کنید. تایم‌فریم اول M1 یا H1 و یک نماد فعال بروکر باشد. | اتصال، status و تاریخچهٔ UTC تأیید شده. ۲۰ کندل بسته با ترمینال از نظر timestamp و OHLC در دقت نماد تطبیق داده شده‌اند. عمق واقعی تاریخچه و رفتار هنگام قطع ثبت شده است. |
| **۱. اسکلت و یک نمودار کامل** | ساخت دو پوشهٔ web/backend، نسخه‌گذاری وابستگی‌ها، migration SQLite، adapter جعلی و واقعی، status/symbols/bars و bundle محلی. کندل، حجم و صفحه‌بندی را بسازید. | پروژه از checkout تمیز با دستورهای ثبت‌شده نصب و اجرا می‌شود. با MT5 خاموش، fixture قابل نمایش است. تغییر نماد سری قدیمی را پاک می‌کند و پیمایش به عقب موقعیت چارت را حفظ می‌کند. |
| **۲. بازار زنده و فضای کاری** | اجرای polling، cache، WebSocket، reconnect، ابزار تغییر نوع چارت، شبکهٔ چارت و ذخیرهٔ workspace. یک خط افقی و trendline را قابل ذخیره کنید. | کندل باز و بسته صحیح‌اند. پس از یک قطع/وصل، شکاف با تاریخچه ترمیم می‌شود. چند چارت از یک کانال مشترک می‌خوانند. چیدمان و ترسیم بعد از بازکردن برنامه برمی‌گردد. |
| **۳. نوشتن اندیکاتور** | SDK، worker، Monaco، خطای خط/ستون، Preview، ذخیرهٔ revision، overlay و pane. SMA، EMA، RSI، MACD و یک سیگنال نمونه را بسازید. | ساخت SMA با پارامتر، نمایش روی دو چارت، بازگشت به revision قبلی و خطای syntax قابل تکرارند. timeout یک اسکریپت دلیل مشخص دارد و feed و UI فعال می‌مانند. |
| **۴. Replay و بک‌تست کندلی** | snapshot، زمان‌بندی رویداد، شبیه‌ساز سفارش، هزینه‌ها، مقایسهٔ runs، خروجی CSV/JSON و marker ورود/خروج. | Replay و بک‌تست روی fixture خروجی سازگار دارند. دو اجرای یکسان، سیگنال، معاملات و متریک یکسان تولید می‌کنند. gap و SL/TP مبهم پوشش داده شده‌اند. |
| **۵. Paper و سفارش دستی Demo** | Paper روی دادهٔ زنده، فرم و preview، دفتر سفارش، سیاست‌های حساب/نماد، ارسال Demo، مانیتور و تطبیق. | Market Buy/Sell و بستن demo در وب و ترمینال تطبیق دارند. ثبت دوبارهٔ سفارش، حساب اشتباه، بازار بسته، حجم نامعتبر، partial fill و timeout مبهم با fixture یا Demo کنترل می‌شوند. |
| **۶. اتوماسیون Demo** | deployment ثابت، سیگنال کندل بسته، gate، kill switch، تطبیق خارجی و تغییر حساب. جداگانه تصمیم‌گیری، quote و نتیجهٔ واقعی را ثبت کنید. | یک سیگنال پس از تکرار WS، refresh، reconnect یا restart دوباره ارسال نمی‌شود. توقف اضطراری برای سفارش در صف آزموده شده است. بستن تب رفتار برنامه را تغییر نمی‌دهد. |
| **۷. اعتبارسنجی تیکی و توسعهٔ تحلیل** | نگهداری تیک، پوشش و model fill دقیق‌تر، پنل مقایسه، آزمون خارج از نمونه، بررسی با Demo و در صورت نیاز EA مستقل. قابلیت‌های تخصصی چارت و آمار اضافه شوند. | بازهٔ ناقص علامت می‌خورد. ترتیب تیک‌های هم‌زمان حفظ می‌شود. اختلاف اجرای کندلی و تیکی و Demo با داده و مدل قابل توضیح است. |
| **۸. بسته‌بندی و انتشار لوکال** | ساخت build وب، runner ویندوز، نصب وابستگی‌های قفل‌شده، startup در نشست کاربر در صورت نیاز، بکاپ و restore، مانیتور و آموزش. Live با تنظیم عمدی فعال می‌شود. | نصب تمیز، رفع خطاهای راه‌اندازی، تست restore و اجرای کامل Demo موفق‌اند. شروع در Research، عدم فعال‌سازی روی حساب عوض‌شده و kill switch دوباره آزموده شده‌اند. |

### شروع روی همین ویندوز

بررسی محلی نسخه‌ها `Python 3.12.10 x64`، `Node.js 24.20.0` و بستهٔ نصب‌شدهٔ `MetaTrader5 5.0.6231` را نشان داد. import بسته و وجود توابع نمونه نیز بررسی شد. یک ورودی MetaTrader 5 در Start menu وجود داشت. مسیر دقیق executable، شمارهٔ build و دسترسی به حساب بروکر در بررسی احراز نشد. wheel رسمی همین نسخه برای CPython 3.12 Windows x86-64 موجود است. نسخه‌ها در شروع فاز صفر ثبت و پس از بررسی سازگاری به فایل قفل منتقل شوند. [فایل‌های انتشار MetaTrader5 5.0.6231](https://pypi.org/project/MetaTrader5/5.0.6231/#files)

در PowerShell ابتدا پیش‌نیازها را بخوانید:

```powershell
py -3.12 -c "import sys, struct; print(sys.version.split()[0], struct.calcsize('P')*8)"
py -3.12 -m pip show MetaTrader5
node --version
git --version
```

برای آزمایش فاز صفر، MT5 را در همان نشست باز کنید، به حساب Demo بروکر وارد شوید و نماد دقیق را از Market Watch بگیرید. مقادیر نمونهٔ زیر را مطابق ترمینال خود جایگزین کنید. `initialize` ممکن است ترمینال تعیین‌شده را راه‌اندازی کند. نمونه صرفاً وضعیت/تاریخچه می‌خواند و `symbol_select` نماد را برای خواندن به Market Watch اضافه می‌کند. [initialize](https://www.mql5.com/en/docs/python_metatrader5/mt5initialize_py) · [symbol_select](https://www.mql5.com/en/docs/python_metatrader5/mt5symbolselect_py)

```powershell
$env:CF_MT5_EXE = 'C:/path/to/terminal64.exe'
$env:CF_MT5_SYMBOL = 'YOUR_BROKER_SYMBOL'

@'
import os
from datetime import datetime, timezone
import MetaTrader5 as mt5

if not mt5.initialize(os.environ["CF_MT5_EXE"], timeout=10_000):
    raise SystemExit(f"MT5 initialize failed: {mt5.last_error()}")

try:
    terminal = mt5.terminal_info()
    account = mt5.account_info()
    if terminal is None or account is None or not terminal.connected:
        raise SystemExit("Terminal is disconnected or account information is unavailable")
    if account.trade_mode != mt5.ACCOUNT_TRADE_MODE_DEMO:
        raise SystemExit("Use the expected demo account for this check")

    symbol = os.environ["CF_MT5_SYMBOL"]
    if not mt5.symbol_select(symbol, True):
        raise SystemExit(f"Symbol selection failed: {mt5.last_error()}")

    bars = mt5.copy_rates_from_pos(symbol, mt5.TIMEFRAME_M1, 1, 20)
    if bars is None or len(bars) == 0:
        raise SystemExit(f"No history returned: {mt5.last_error()}")

    print(f"terminal_build={terminal.build}; closed_bars={len(bars)}")
    for bar in sorted(bars, key=lambda row: int(row["time"])):
        stamp = datetime.fromtimestamp(int(bar["time"]), tz=timezone.utc)
        print(stamp.isoformat(), *(bar[field] for field in ("open", "high", "low", "close")))
finally:
    mt5.shutdown()
'@ | py -3.12 -
```

در صورت خطا، مسیر ترمینال، نشست کاربر و دسترسی حساب را بررسی کنید. اگر نتیجه تهی بود، وجود نماد و پسوند بروکر، دادهٔ محلی و `Max. bars in chart` را کنترل کنید. کمتر از ۲۰ کندل یک نتیجهٔ دارای پوشش محدود است. برای شرط پذیرش، بازه و ظرفیت ترمینال را بررسی کنید و روی نماد دارای داده دوباره اجرا کنید. کنار زمان UTC نمونه، منطقهٔ زمانی نمایش یا خروجی مرجع ترمینال را ثبت کنید تا تطبیق OHLC با کندل اشتباه انجام نشود.

بعد از فاز صفر، git را در ریشهٔ پروژه راه‌اندازی کنید و `pyproject.toml`، فایل قفل Python، `package-lock.json` و تنظیم نمونهٔ بدون secret را اضافه کنید. در توسعه frontend از proxy به API، و در اجرای روزمره از bundle همان origin استفاده شود. نام دستورهایی مانند `scripts/check.ps1`، `scripts/dev.ps1`، `scripts/start.ps1` و `scripts/backup.ps1` پیشنهادی است و باید هنگام پیاده‌سازی به دستورهای واقعی تبدیل شوند. نصب تکرارپذیر، آغاز برنامه، ساخت bundle و اجرای تست‌ها باید از ریشهٔ پروژه کار کنند.

## ۱۰. ماتریس آزمون و تحویل

| لایه | آزمون‌های کلیدی |
|---|---|
| واحد | UTC و مرز بازه، digits و tick size، volume step، warmup، مقادیر ثابت SMA/EMA/RSI/MACD، خروجی بدون repaint برای کندل بسته، fill کندل بعد، gap، محاسبهٔ هزینه و Drawdown. |
| یکپارچه با MT5 جعلی | کندل تکراری و اصلاحی، event نامرتب، snapshot + delta، تغییر حساب، قطع/وصل، quote کهنه، تکرار idempotency، crash پس از ثبت `SUBMITTING`، retcode گمنام، تأخیر نتیجه، partial، سفارش خارجی و بازیابی پوشش. |
| یکپارچه واقعی فقط‌خواندنی و Demo | مقایسهٔ OHLC/تیک با ترمینال، تفاوت نمادها و filling mode، Match order/deal/position، تعطیلی یا نبود quote، بستن/لغو، restart و اجرای چند سیگنال روی حساب Demo. موارد نادر مانند partial و خطای مبهم می‌توانند با fixture قطعی آزموده شوند. |
| مرورگر | تغییر نماد و بازکردن چند پنل، بزرگ‌نمایی/موقعیت دید، ذخیرهٔ layout، تشخیص خطای کد، علامت ورود/خروج، مقایسهٔ گزارش، فرم سفارش، تغییر وضعیت و توقف اضطراری. Playwright با fixture و مسیر دستی Demo. |
| کارایی و بازیابی | اندازه‌گیری با ۴ چارت و تاریخچهٔ صفحه‌بندی‌شده، حافظه و latency هنگام backtest، صف و keep-alive، restore فایل و تطبیق وضعیت بعد از خاموش‌شدن اجباری. سخت‌افزار، تعداد نماد/کندل، بازهٔ polling و p95 ثبت شوند. |
| دسترسی محلی | Origin نامعتبر برای HTTP/WS رد شود. مسیر اجرای اسکریپت و معامله بدون session معتبر رد شود. عملیات Research/Paper هیچ فراخوانی ارسال به adapter واقعی نداشته باشند. Active Live پس از restart یا account switch بازیابی خودکار نشود. |

**تحویل نهایی پروژه** شامل build محلی، راه‌انداز PowerShell، پیکربندی نمونه، migration و بکاپ، اندیکاتورهای نمونه، استراتژی نمونه، سند شیوهٔ استفاده، fixtureها، گزارش آزمون Demo و دستور خاموش کردن اتوماسیون است. معیار نمایش موفقیت این سناریو است که یک اندیکاتور را در وب بنویسید، روی دو چارت ببینید، دو استراتژی را با Snapshot یکسان مقایسه کنید و یک سیگنال از همان revision را با وضعیت و fill قابل ردیابی در MT5 Demo مشاهده کنید.

## ۱۱. ثبت شواهد و تصمیم‌های باز

دامنهٔ بررسی، checkout محلی OpenChart، مستندات عمومی سازندگان، صفحهٔ Quix و پیش‌نیازهای نصب‌شدهٔ ویندوز بود. عبارت‌ها و مسیرهای محوری بررسی شامل `MetaTrader5 Python IPC`، `copy_rates_range UTC Max bars`، `MqlTradeResult`، `Strategy Tester real ticks`، `Lightweight Charts panes/NOTICE` و `Quix Finance Charts` بودند. برای رفتار API و مجوز از مستندات سازنده، فرادادهٔ انتشار و فایل مجوز استفاده شد. شاهد کد و مستند OpenChart از checkout محلی است.

| تصمیم یا ادعا | شاهد و محدودهٔ آن | بررسی هنگام ساخت |
|---|---|---|
| اتصال مستقیم محلی از Python | مستندات MetaQuotes اتصال IPC را توصیف می‌کند. نسخهٔ بسته و ورودی Start menu به‌صورت محلی مشاهده شد. [مرجع اتصال](https://www.mql5.com/en/docs/python_metatrader5) | تست مسیر اجرایی، build و حساب دمو در فاز صفر. |
| امکان نمایش چند چارت و ویرایش اندیکاتور به سبک گردش کار OpenChart | فایل‌های معماری و کد محلی، commit و مسیرهای بخش ۲. اجرای OpenChart اندازه‌گیری نشده است. | ساخت عمودی یک چارت و یک اندیکاتور سپس چندچارت. |
| امکان رندر چارت مالی و نمودار تحلیل | قابلیت مستند Lightweight Charts و ECharts. دستهٔ `Finance Charts` در HTML Quix مشاهده شد. جزئیات/مجوز نمونه‌های آن باز است. [مستندات renderer](https://tradingview.github.io/lightweight-charts/docs) · [Quix](https://quixstudio.net/free/components#charts) | تست چهارچارت و بررسی مجوز هر نمونه پیش از استفاده از کد آن. |
| شبیه‌سازی و ارسال قابل مقایسه | مدل رویداد، هزینه و تطبیق طرح پیشنهادی است. MetaQuotes تفاوت قیمت و مدل تیک را توضیح می‌دهد. [مدل تیک](https://www.metatrader5.com/en/terminal/help/algotrading/tick_generation) | fixture قطعی، سپس Replay، Paper و مقایسهٔ Demo. |
| حدود خاص بروکر | تاریخچهٔ واقعی، suffix، ساعات بازار، commission/swap، نوع حساب، filling و تأخیر روی این حساب هنوز معلوم نیست. [محدودهٔ تاریخچه](https://www.mql5.com/en/docs/python_metatrader5/mt5copyratesfrom_py) · [مشخصات نماد](https://www.mql5.com/en/docs/constants/environment_state/marketinfoconstants) | ثبت مشخصات در فاز صفر تا پنج و استفاده از مقدار واقعی در فاز Demo. |

این سند نقشهٔ اجرای پروژه است. در تهیهٔ آن فایل‌های مرجع، HTML صفحهٔ Quix، نسخه‌های محیط و نحو مثال‌های Python بررسی شدند. نمونهٔ اتصال فاز صفر، اجرای OpenChart، بک‌تست و معامله در این بررسی اجرا نشدند.
