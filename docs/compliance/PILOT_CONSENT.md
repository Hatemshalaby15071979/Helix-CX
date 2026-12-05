# Pilot consent form — Helix-CX closed pilot

> **Self-prepared, not legal advice, not reviewed by a lawyer.**
> For Tier 1 only: a few consenting adults you know, on this machine, LAN/VPN
> only. Not for customers, not for payment, not over the public internet.

**Version:** 0.1 (2026-12-05)

---

## English

**What this is.** You are trying an early version of an Arabic contact-centre
assistant. It is not a product yet. It may answer wrongly, may misunderstand
your dialect, and may stop working without notice.

**What we record.** Your name and contact details, what you type or say, the
transcript of your voice, the actions the assistant proposed and who approved
them, and security audit events. We do **not** record audio unless the operator
told you it is switched on.

**How long.** Voice transcripts 30 days; chat 90 days; approval and tool content
90 days; audit events 365 days. You can ask for earlier deletion at any time.

**Who sees it.** Only the operator of this pilot, on this machine. Nothing is
sent to an external provider. Nothing is published.

**Risks you accept.** The assistant may produce a wrong or inappropriate answer.
Do not enter national ID numbers, bank details, health information or anything
about another person. If you do, it will be stored until the retention period
ends or you ask for erasure.

**Your choices.** You can stop at any time; ask for a copy of your data; ask for
correction; ask for erasure; withdraw this consent. Contact: `[CONTACT]`.

**Declaration.** I am 18 or older. I have read this form. I agree to take part.

Name: ______________________  Signature: ______________  Date: __________

---

## العربية

**ما هذا؟** أنت تجرّب نسخة مبكّرة من مساعد عربي لمراكز الاتصال. ليس منتجًا
نهائيًّا. قد يجيب خطأً، وقد لا يفهم لهجتك، وقد يتوقف دون إشعار.

**ما نسجّله.** اسمك وبيانات تواصلك، وما تكتبه أو تقوله، ونص مكالمتك،
والإجراءات التي اقترحها المساعد ومن وافق عليها، وأحداث التدقيق الأمني. ولا
نسجّل الصوت إلا إذا أبلغك المشغّل أنه مفعّل.

**المدة.** نصوص المكالمات 30 يومًا؛ المحادثات 90 يومًا؛ محتوى الموافقات
والأدوات 90 يومًا؛ أحداث التدقيق 365 يومًا. ويمكنك طلب الحذف قبل ذلك في أي وقت.

**من يطّلع.** مشغّل التجربة فقط، على هذا الجهاز. لا يُرسَل شيء إلى مزوّد خارجي،
ولا يُنشَر شيء.

**مخاطر توافق عليها.** قد يقدّم المساعد إجابة خاطئة أو غير مناسبة. لا تُدخل
أرقام الهوية الوطنية أو بيانات بنكية أو معلومات صحية أو بيانات شخص آخر. وإن
أدخلتها فستُخزَّن إلى انتهاء مدة الاحتفاظ أو إلى أن تطلب المحو.

**خياراتك.** يمكنك التوقف في أي وقت؛ وطلب نسخة من بياناتك؛ وطلب التصحيح؛
وطلب المحو؛ وسحب هذه الموافقة. للتواصل: `[جهة الاتصال]`.

**إقرار.** عمري 18 سنة أو أكثر. قرأت هذا النموذج. أوافق على المشاركة.

الاسم: ______________________  التوقيع: ______________  التاريخ: __________

---

## Operator record (do not leave blank)

| Field | Value |
|---|---|
| Consent purpose string used in `consent_records` | `pilot-participation` |
| Source string | `pilot-consent-form-v1` |
| Recorded with | `python -m app.services.dsr consent --purpose pilot-participation --status granted --source pilot-consent-form-v1 --apply` |
| Paper copy stored at | `[PATH]` |
