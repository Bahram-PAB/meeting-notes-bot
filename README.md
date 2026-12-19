# meeting-notes-bot

ضبط جلسات کاری → رونویسی و خلاصه با Gemini → ارسال به تلگرام.

## جریان کار

1. فایل صوتی در پوشه‌ی درایو (که با حساب سرویس‌اکانت شیر شده) گذاشته می‌شود.
2. هر ۱۵ دقیقه، GitHub Actions پوشه را چک می‌کند.
3. فایل صوتی با ffmpeg به mp3 یکنواخت تبدیل و در صورت نیاز به قطعه‌های ۲۰ دقیقه‌ای تقسیم می‌شود.
4. هر قطعه با Gemini رونویسی می‌شود؛ متن‌ها به هم می‌چسبند.
5. خلاصه + نکات کلیدی + اقدامات با Gemini از متن ساخته می‌شود.
6. تلگرام: پیام خلاصه + فایل Word متن کامل (راست‌چین).
7. فایل به پوشه‌ی `done` منتقل می‌شود (پردازش تکراری ممکن نیست). در صورت خطا به `failed` و اطلاع در تلگرام.

## Secrets (Settings → Secrets and variables → Actions)

| نام | مقدار |
|---|---|
| `GEMINI_API_KEY` | کلید Gemini API (سطح رایگان کافی است) |
| `TELEGRAM_BOT_TOKEN` | توکن ربات از BotFather |
| `TELEGRAM_CHAT_ID` | آیدی چت مقصد |
| `GDRIVE_SA_JSON` | کلید JSON حساب سرویس (یا base64 آن) |
| `GDRIVE_FOLDER_ID` | آیدی پوشه‌ی درایو |

اختیاری: variable با نام `GEMINI_MODEL` (پیش‌فرض `gemini-2.5-flash`).

## تست

پنل Actions → meeting-notes → Run workflow → گزینه‌ی `selftest` را تیک بزنید (فقط کلید Gemini و ffmpeg تست می‌شود).
