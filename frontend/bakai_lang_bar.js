/* BakAI-II Shared 4-Language Bar (עב | EN | ไท | മ) matching BakAI-1 UX
 * Auto-mounts into app headers and translates UI text safely without breaking event handlers.
 */
(function () {
  const OPTIONS = [
    { code: 'he', idx: 0, label: 'עב', dir: 'rtl' },
    { code: 'en', idx: 1, label: 'EN', dir: 'ltr' },
    { code: 'th', idx: 2, label: 'ไทย', dir: 'ltr' },
    { code: 'ml', idx: 3, label: 'മ', dir: 'ltr' },
  ];

  // Dictionary sorted longest-key-first at runtime for clean substring replacement
  const DICT = {
    'ביקור היום': { en: "Today's Visit", th: 'เยี่ยมวันนี้', ml: 'ഇന്നത്തെ സന്ദർശനം' },
    'עבור אל': { en: 'Go To', th: 'ไปที่', ml: 'പോകുക' },
    'טילוף ומעקב': { en: 'Hoof Care', th: 'ดูแลกีบ', ml: 'കുളമ്പ് പരിചരണം' },
    'תור טילוף': { en: 'Trim Queue', th: 'คิวตัดแต่งกีบ', ml: 'ട്രിം ക്യൂ' },
    'דרישה חדשה': { en: 'New Request', th: 'เพิ่มรายการ', ml: 'പുതിയ അഭ്യർത്ഥന' },
    'סבב טילוף': { en: 'Trim Round', th: 'รอบตัดแต่งกีบ', ml: 'ട്രിം റൗണ്ട്' },
    'היסטוריה ונעה': { en: 'History & NOA', th: 'ประวัติ & NOA', ml: 'ചരിത്രം & NOA' },
    'חוקי תור': { en: 'Queue Rules', th: 'กฎคิว', ml: 'ക്യൂ നിയമങ്ങൾ' },
    'מעקבים': { en: 'Follow-ups', th: 'ติดตามผล', ml: 'ഫോളോ-അപ്പുകൾ' },
    'תור טילוף יומי מ־CattleEye ודרישות הרפת': { en: 'Daily CattleEye Hoof Queue & Farm Requests', th: 'คิวตัดแต่งกีบประจำวันจาก CattleEye และคำขอฟาร์ม', ml: 'ദൈനംദിന CattleEye ഹൂഫ് ക്യൂ & ഫാം അഭ്യർത്ഥനകൾ' },
    'הוסף את כל מומלצות CattleEye לתור': { en: 'Add All CattleEye Recs to Queue', th: 'เพิ่มวัวแนะนำ CattleEye ทั้งหมดเข้าคิว', ml: 'എല്ലാ CattleEye ശുപാർശകളും ചേർക്കുക' },
    'אין נתוני CattleEye לרפת זו — ניתן להוסיף פרות בדרישה ידנית או בסבב טילוף': { en: 'No CattleEye data for this farm — add cows via Manual Request or Trim Round', th: 'ไม่มีข้อมูล CattleEye สำหรับฟาร์มนี้ — เพิ่มวัวได้ใน เพิ่มคำขอ หรือ รอบตัดแต่งกีบ', ml: 'ഈ ഫാമിന് CattleEye ഡാറ്റയില്ല — മാന്വൽ വഴിയോ റൗണ്ട് വഴിയോ ചേർക്കുക' },
    'אין פרות בתור כרגע. לחץ "דרישה ידנית" או "סבב טילוף" להוספה.': { en: 'No cows in queue right now. Click "Manual Request" or "Trim Round" to add.', th: 'ไม่มีวัวในคิวตอนนี้ กด "เพิ่มคำขอ" หรือ "รอบตัดแต่งกีบ" เพื่อเพิ่ม', ml: 'ഇപ്പോൾ ക്യൂവിൽ പശുക്കളില്ല. ചേർക്കാൻ "മാന്വൽ" അല്ലെങ്കിൽ "റൗണ്ട്" ക്ലിക്ക് ചെയ്യുക.' },
    'טוען נתונים חיים מהעדר...': { en: 'Loading live herd data...', th: 'กำลังโหลดข้อมูลฝูงวัวสด...', ml: 'തത്സമയ ഡാറ്റ ലോഡ് ചെയ്യുന്നു...' },
    'טוען תור טילוף...': { en: 'Loading hoof queue...', th: 'กำลังโหลดคิวตัดแต่งกีบ...', ml: 'ഹൂഫ് ക്യൂ ലോഡ് ചെയ്യുന്നു...' },
    'טוען נתוני משימה ו־4 רגליים...': { en: 'Loading task & 4-leg data...', th: 'กำลังโหลดข้อมูลงานและ 4 ขา...', ml: 'ടാസ്ക്കും 4 കാലുകളുടെയും വിവരങ്ങളും ലോഡ് ചെയ്യുന്നു...' },
    'טוען מעקבים...': { en: 'Loading follow-ups...', th: 'กำลังโหลดรายการติดตาม...', ml: 'ഫോളോ-അപ്പുകൾ ലോഡ് ചെയ്യുന്നു...' },
    'טוען היסטוריה...': { en: 'Loading history...', th: 'กำลังโหลดประวัติ...', ml: 'ചരിത്രം ലോഡ് ചെയ്യുന്നു...' },
    'טוען...': { en: 'Loading...', th: 'กำลังโหลด...', ml: 'ലോഡ് ചെയ്യുന്നു...' },
    'בתור פתוח (דחופות)': { en: 'Open Queue (Urgent)', th: 'คิวเปิด (เร่งด่วน)', ml: 'തുറന്ന ക്യൂ (അടിയന്തരം)' },
    'מומלצות CattleEye נוספות': { en: 'More CattleEye Recs', th: 'แนะนำเพิ่มเติม CattleEye', ml: 'കൂടുതൽ CattleEye ശുപാർശകൾ' },
    'במעקב חוזר': { en: 'In Follow-up', th: 'กำลังติดตามผล', ml: 'ഫോളോ-അപ്പിൽ' },
    'בוצעו (היסטוריה)': { en: 'Completed (History)', th: 'ทำเสร็จแล้ว (ประวัติ)', ml: 'പൂർത്തിയായി (ചരിത്രം)' },
    'דרישה ידנית': { en: 'Manual Request', th: 'เพิ่มคำขอเอง', ml: 'മാന്വൽ അഭ്യർത്ഥന' },
    'חיפוש לפי מספר פרה או קבוצה...': { en: 'Search by cow # or group...', th: 'ค้นหาตามเบอร์วัวหรือกลุ่ม...', ml: 'പശു നമ്പർ അല്ലെങ്കിൽ ഗ്രൂപ്പ് തിരയുക...' },
    'הקלד מספר אוזן או קבוצה...': { en: 'Type ear tag # or group...', th: 'พิมพ์เบอร์หูวัวหรือกลุ่ม...', ml: 'ടാഗ് നമ്പർ അല്ലെങ്കിൽ ഗ്രൂപ്പ് ടൈപ്പ് ചെയ്യുക...' },
    'חיפוש פרה או קבוצה בסבב...': { en: 'Search cow or group in round...', th: 'ค้นหาวัวหรือกลุ่มในรอบ...', ml: 'റൗണ്ടിൽ പശുവിനെ തിരയുക...' },
    'חיפוש אבחנה או קוד...': { en: 'Search diagnosis or code...', th: 'ค้นหาการวินิจฉัยหรือรหัส...', ml: 'രോഗനിർണയമോ കോഡോ തിരയുക...' },
    'רשימה מצומצמת': { en: 'Compact List', th: 'แบบตารางย่อ', ml: 'ചുരുക്കിയ പട്ടിക' },
    'כרטיסים': { en: 'Cards', th: 'แบบการ์ด', ml: 'കാർഡുകൾ' },
    'שיתוף למטלף': { en: 'Share w/ Trimmer', th: 'แชร์ให้ช่างกีบ', ml: 'ട്രിമ്മറുമായി പങ്കിടുക' },
    'שיתוף סבב למטלף': { en: 'Share Round w/ Trimmer', th: 'แชร์รอบให้ช่างกีบ', ml: 'റൗണ്ട് പങ്കിടുക' },
    'קישור שיתוף מאובטח למטלף': { en: 'Secure Trimmer Share Link', th: 'ลิงก์แชร์ปลอดภัยสำหรับช่างกีบ', ml: 'സുരക്ഷിത ട്രിമ്മർ ഷെയർ ലിങ്ക്' },
    'הקישור מאפשר למטלף לעבוד על הסבב/תור ולתעד 4 רגליים מהטלפון למשך 7 ימים, ללא חשיפת קוד הרפת או הגדרות הניהול.': { en: 'Allows the trimmer to work on the round/queue and record 4 legs from mobile for 7 days without exposing farm code or admin settings.', th: 'ลิงก์นี้ให้ช่างกีบทำงานบนรอบ/คิวและบันทึก 4 ขาจากมือถือได้ 7 วัน โดยไม่เปิดเผยรหัสฟาร์มหรือการตั้งค่าผู้ดูแล', ml: 'ഫാം കോഡോ ക്രമീകരണങ്ങളോ കാണിക്കാതെ 7 ദിവസത്തേക്ക് 4 കാലുകൾ രേഖപ്പെടുത്താൻ ഇത് സഹായിക്കുന്നു.' },
    'העתק קישור': { en: 'Copy Link', th: 'คัดลอกลิงก์', ml: 'ലിങ്ക് പകർത്തുക' },
    'שלח בווטסאפ': { en: 'Send via WhatsApp', th: 'ส่งทาง WhatsApp', ml: 'WhatsApp-ൽ അയയ്ക്കുക' },
    'קישור מטלף': { en: 'Trimmer Link', th: 'ลิงก์ช่างกีบ', ml: 'ട്രിമ്മർ ലിങ്ക്' },
    'תעד טילוף (4 רגליים)': { en: 'Record Trim (4 Legs)', th: 'บันทึกตัดแต่งกีบ (4 ขา)', ml: 'ട്രിം രേഖപ്പെടുത്തുക (4 കാൽ)' },
    'פתח משימה ותעד': { en: 'Open Task & Record', th: 'เปิดงานและบันทึก', ml: 'തുറന്ന് രേഖപ്പെടുത്തുക' },
    'פתח ותעד': { en: 'Open & Record', th: 'เปิดและบันทึก', ml: 'തുറന്ന് രേഖപ്പെടുത്തുക' },
    'תעד': { en: 'Record', th: 'บันทึก', ml: 'രേഖപ്പെടുത്തുക' },
    'המלצת CattleEye': { en: 'CattleEye Rec', th: 'แนะนำจาก CattleEye', ml: 'CattleEye ശുപാർശ' },
    'זיהוי CattleEye': { en: 'CattleEye Alert', th: 'ตรวจพบโดย CattleEye', ml: 'CattleEye കണ്ടെത്തൽ' },
    'וידאו CattleEye': { en: 'CattleEye Video', th: 'วิดีโอ CattleEye', ml: 'CattleEye വീഡിയോ' },
    'ציון צליעה גבוה': { en: 'High Lameness Score', th: 'คะแนนเดินกะเผลกสูง', ml: 'ഉയർന്ന മുടന്ത് സ്കോർ' },
    'מעקב ניידות': { en: 'Mobility Watch', th: 'ติดตามการเดิน', ml: 'ചലന നിരീക്ഷണം' },
    'הוספת בקשת טילוף ידנית': { en: 'Add Manual Hoof Trim Request', th: 'เพิ่มคำขอตัดแต่งกีบด้วยตนเอง', ml: 'മാന്വൽ ഹൂഫ് ട്രിം അഭ്യർത്ഥന' },
    'כלול פרות שיצאו': { en: 'Include Exited Cows', th: 'รวมวัวที่คัดออกแล้ว', ml: 'പുറത്തുപോയ പശുക്കളെ ഉൾപ്പെടുത്തുക' },
    'סיבה חופשית (עד 16 תווים)': { en: 'Custom reason (max 16 chars)', th: 'ระบุสาเหตุ (ไม่เกิน 16 ตัวอักษร)', ml: 'മറ്റ് കാരണം (16 അക്ഷരം വരെ)' },
    'שמור בקשות טילוף': { en: 'Save Trim Requests', th: 'บันทึกคำขอตัดแต่งกีบ', ml: 'അഭ്യർത്ഥനകൾ സംരക്ഷിക്കുക' },
    'לא נמצאו פרות': { en: 'No cows found', th: 'ไม่พบวัว', ml: 'പശുക്കളെ കണ്ടെത്തിയില്ല' },
    'מקאטלאיי': { en: 'CattleEye', th: 'จาก CattleEye', ml: 'CattleEye' },
    'לפני יבוש': { en: 'Pre-Dry Off', th: 'ก่อนพักรีด', ml: 'ഡ്രൈ-ഓഫിന് മുമ്പ്' },
    'בעיתו': { en: 'Routine / Due', th: 'ตามกำหนด', ml: 'സമയമായത്' },
    'צליעה': { en: 'Lameness', th: 'เดินกะเผลก', ml: 'മുടന്ത്' },
    'שגרתי': { en: 'Routine', th: 'ตามรอบปกติ', ml: 'സാധാരണ' },
    'דחיפות:': { en: 'Urgency:', th: 'ความเร่งด่วน:', ml: 'അടിയന്തരാവസ്ഥ:' },
    'דחיפות': { en: 'Urgency', th: 'ความเร่งด่วน', ml: 'അടിയന്തരാവസ്ഥ' },
    'דחוף': { en: 'Urgent', th: 'เร่งด่วน', ml: 'അടിയന്തരം' },
    'רגיל': { en: 'Normal', th: 'ปกติ', ml: 'സാധാരണ' },
    'סיבה:': { en: 'Reason:', th: 'สาเหตุ:', ml: 'കാരണം:' },
    'סיבה / מקור': { en: 'Reason / Source', th: 'สาเหตุ / แหล่งที่มา', ml: 'കാരണം / ഉറവിടം' },
    'ניידות:': { en: 'Mobility:', th: 'คะแนนการเดิน:', ml: 'ചലനം:' },
    'ניידות': { en: 'Mobility', th: 'การเดิน', ml: 'ചലനം' },
    'רגליים קודמות': { en: 'Prev. Legs', th: 'ขาก่อนหน้า', ml: 'മുൻ കാലുകൾ' },
    'סבבי טילוף עדר (מטלף)': { en: 'Herd Trim Rounds (Trimmer)', th: 'รอบตัดแต่งกีบทั้งฝูง (ช่างกีบ)', ml: 'ഹെർഡ് ട്രിം റൗണ്ടുകൾ' },
    'בחר סבב קיים או צור סבב חדש ישירות ממצבת הפרות הפעילות ב־BakAI-II': { en: 'Pick an existing round or create one directly from active cows in BakAI-II', th: 'เลือกรอบที่มีอยู่หรือสร้างรอบใหม่จากรายชื่อวัวที่ใช้งานใน BakAI-II', ml: 'നിലവിലുള്ള റൗണ്ട് തിരഞ്ഞെടുക്കുക അല്ലെങ്കിൽ പുതിയത് സൃഷ്ടിക്കുക' },
    '+ פתח סבב חדש מהעדר': { en: '+ New Round from Herd', th: '+ เปิดรอบใหม่จากฝูงวัว', ml: '+ പുതിയ റൗണ്ട് തുടങ്ങുക' },
    'פתח סבב חדש מהעדר': { en: 'New Round from Herd', th: 'เปิดรอบใหม่จากฝูงวัว', ml: 'പുതിയ റൗണ്ട് തുടങ്ങുക' },
    'פתיחת סבב טילוף חדש מהעדר': { en: 'Create New Trim Round from Herd', th: 'สร้างรอบตัดแต่งกีบใหม่จากฝูงวัว', ml: 'പുതിയ ട്രിം റൗണ്ട് സൃഷ്ടിക്കുക' },
    'שם הסבב': { en: 'Round Name', th: 'ชื่อรอบ', ml: 'റൗണ്ട് പേര്' },
    'הערה (אופציונלי)': { en: 'Note (optional)', th: 'หมายเหตุ (ไม่บังคับ)', ml: 'കുറിപ്പ് (ഓപ്ഷണൽ)' },
    'הערה למטלף / רפתן': { en: 'Note for trimmer / farmer', th: 'หมายเหตุถึงช่างกีบ / เจ้าของฟาร์ม', ml: 'കുറിപ്പ്' },
    'צור סבב טילוף': { en: 'Create Trim Round', th: 'สร้างรอบตัดแต่งกีบ', ml: 'റൗണ്ട് സൃഷ്ടിക്കുക' },
    'אין סבבי טילוף עדיין — לחץ "+ פתח סבב חדש מהעדר"': { en: 'No trim rounds yet — click "+ New Round from Herd"', th: 'ยังไม่มีรอบตัดแต่งกีบ — กด "+ เปิดรอบใหม่จากฝูงวัว"', ml: 'ഇതുവരെ റൗണ്ടുകളൊന്നുമില്ല' },
    'הדפס סבב': { en: 'Print Round', th: 'พิมพ์รอบ', ml: 'റൗണ്ട് പ്രിന്റ്' },
    'הדפס יום': { en: 'Print Day', th: 'พิมพ์วันนี้', ml: 'ഇന്നത്തെ പ്രിന്റ്' },
    'סגור סבב': { en: 'Close Round', th: 'ปิดรอบ', ml: 'റൗണ്ട് അടയ്ക്കുക' },
    'פתח סבב': { en: 'Reopen Round', th: 'เปิดรอบอีกครั้ง', ml: 'റൗണ്ട് തുറക്കുക' },
    'הסתר שטולפו': { en: 'Hide Trimmed', th: 'ซ่อนวัวที่ทำแล้ว', ml: 'ട്രിം ചെയ്തവ മറയ്ക്കുക' },
    'טיפול אחרון בצליעה': { en: 'Last Lameness Treat', th: 'รักษากะเผลกล่าสุด', ml: 'അവസാന മുടന്ത് ചികിത്സ' },
    'אין ממצאים קודמים לרגל זו': { en: 'No prior findings for this leg', th: 'ไม่มีประวัติขานี้', ml: 'ഈ കാലിൽ മുൻ രേഖകളില്ല' },
    'רגל תקינה ללא ממצאים חריגים': { en: 'Normal leg, no abnormal findings', th: 'ขาปกติ ไม่พบอาการผิดปกติ', ml: 'സാധാരണ കാൽ' },
    'תאריך טילוף:': { en: 'Trim Date:', th: 'วันที่ตัดแต่ง:', ml: 'ട്രിം തീയതി:' },
    'ללא תאריך': { en: 'No date', th: 'ไม่มีวันที่', ml: 'തീയതിയില്ല' },
    'טילוף קודם': { en: 'Last Trim', th: 'ตัดแต่งล่าสุด', ml: 'അവസാന ട്രിം' },
    'בביצוע': { en: 'In Progress', th: 'กำลังดำเนินการ', ml: 'പുരോഗമിക്കുന്നു' },
    'נסגר': { en: 'Closed', th: 'ปิดแล้ว', ml: 'അടച്ചു' },
    'בטיפול': { en: 'In Progress', th: 'กำลังทำ', ml: 'ചികിത്സയിൽ' },
    'ממתין': { en: 'Pending', th: 'รอดำเนินการ', ml: 'കാത്തിരിക്കുന്നു' },
    'פרות במעקב חוזר': { en: 'Follow-up Cows', th: 'วัวติดตามอาการซ้ำ', ml: 'ഫോളോ-അപ്പ് പശുക്കൾ' },
    'אין פרות במעקב חוזר כרגע.': { en: 'No cows in follow-up right now.', th: 'ไม่มีวัวติดตามผลในขณะนี้', ml: 'ഇപ്പോൾ ഫോളോ-അപ്പ് പശുക്കളില്ല.' },
    'החזר לתור': { en: 'Return to Queue', th: 'ส่งกลับเข้าคิว', ml: 'ക്യൂവിലേക്ക് തിരികെ അയയ്ക്കുക' },
    'היסטוריית ביצועים וטבלת סיכום לנעה': { en: 'Trim History & NOA Summary Table', th: 'ประวัติการทำงานและตารางสรุปส่ง NOA', ml: 'ട്രിം ചരിത്രവും NOA സംഗ്രഹ പട്ടികയും' },
    'כולל כל הטילופים ההיסטוריים שיובאו מ־BakAI-1 (גם רשומות ללא משימת אב) ואפשרות העתקה או שליחה ל־NOA Outbox': { en: 'Includes all historical trims imported from BakAI-1 and copy/send to NOA Outbox', th: 'รวมประวัติการตัดแต่งกีบทั้งหมดจาก BakAI-1 และสามารถคัดลอกหรือส่งเข้า NOA Outbox ได้', ml: 'BakAI-1-ൽ നിന്നുള്ള എല്ലാ പഴയ ട്രിമ്മുകളും ഇതിൽ ഉൾപ്പെടുന്നു' },
    'אין היסטוריית טילופים עדיין.': { en: 'No trim history yet.', th: 'ยังไม่มีประวัติการตัดแต่งกีบ', ml: 'ട്രിം ചരിത്രം ഇതുവരെയില്ല.' },
    'כולן תקינות': { en: 'All OK', th: 'ปกติทั้งหมด', ml: 'എല്ലാം സാധാരണ' },
    'טבלת סיכום לנעה': { en: 'NOA Summary Table', th: 'ตารางสรุป NOA', ml: 'NOA സംഗ്രഹ പട്ടിക' },
    'העתק לאקסל/נעה': { en: 'Copy for Excel/NOA', th: 'คัดลอกลง Excel/NOA', ml: 'Excel/NOA-ലേക്ക് പകർത്തുക' },
    'שגר ל־NOA Outbox': { en: 'Send to NOA Outbox', th: 'ส่งเข้า NOA Outbox', ml: 'NOA Outbox-ലേക്ക് അയയ്ക്കുക' },
    'שם אבחנה': { en: 'Diagnosis Name', th: 'ชื่อการวินิจฉัย', ml: 'രോഗനിർണയ പേര്' },
    'שם טיפול': { en: 'Treatment Name', th: 'ชื่อการรักษา', ml: 'ചികിത്സാ പേര്' },
    'הערה (רגל/ממצא)': { en: 'Note (Leg/Finding)', th: 'หมายเหตุ (ขา/อาการที่พบ)', ml: 'കുറിപ്പ് (കാൽ/കണ്ടെത്തൽ)' },
    '4 רגליים': { en: '4 Legs', th: '4 ขา', ml: '4 കാൽ' },
    'ממצאים וטיפולים': { en: 'Findings & Treatments', th: 'อาการที่พบและการรักษา', ml: 'കണ്ടെത്തലുകളും ചികിത്സകളും' },
    'חוקי תעדוף תור מ־CattleEye': { en: 'CattleEye Queue Priority Rules', th: 'กฎการจัดลำดับความสำคัญคิว CattleEye', ml: 'CattleEye ക്യൂ മുൻഗണനാ നിയമങ്ങൾ' },
    'הגדרות אלו קובעות אילו פרות נכנסות לתור המומלצות על סמך ציוני הניידות של CattleEye ותאריך הטילוף האחרון.': { en: 'These settings decide which cows enter the recommended queue from CattleEye mobility scores and last trim date.', th: 'การตั้งค่านี้กำหนดว่าวัวตัวใดจะถูกแนะนำเข้าคิวตามคะแนนการเดิน CattleEye และวันที่ตัดแต่งล่าสุด', ml: 'CattleEye സ്കോറും അവസാന ട്രിം തീയതിയും അടിസ്ഥാനമാക്കി പശുക്കളെ തിരഞ്ഞെടുക്കുന്നു.' },
    'שמור חוקי תור': { en: 'Save Queue Rules', th: 'บันทึกกฎคิว', ml: 'നിയമങ്ങൾ സംരക്ഷിക്കുക' },
    'ימי חסימה אחרי טילוף': { en: 'Cooldown days after trim', th: 'จำนวนวันเว้นหลังตัดแต่งกีบ', ml: 'ട്രിമ്മിന് ശേഷമുള്ള ഇടവേള (ദിവസം)' },
    'ציון הליכה דחוף מעל': { en: 'Urgent mobility score >=', th: 'คะแนนการเดินเร่งด่วนตั้งแต่', ml: 'അടിയന്തര ചലന സ്കോർ >=' },
    'עלייה דחופה בנקודות': { en: 'Urgent point rise >=', th: 'คะแนนพุ่งขึ้นเร่งด่วน >=', ml: 'അടിയന്തര സ്കോർ വർദ്ധന >=' },
    'חלון ימים לחישוב עלייה': { en: 'Rise calculation window (days)', th: 'ช่วงวันคำนวณการเพิ่มขึ้น (วัน)', ml: 'വർദ്ധന കണക്കാക്കുന്ന ദിവസങ്ങൾ' },
    'ציון מינימלי לבינונית': { en: 'Min score for medium', th: 'คะแนนขั้นต่ำระดับกลาง', ml: 'ഇടത്തരം ചുരുങ്ങിയ സ്കോർ' },
    'עלייה מינימלית לבינונית': { en: 'Min rise for medium', th: 'การเพิ่มขึ้นขั้นต่ำระดับกลาง', ml: 'ഇടത്തരം ചുരുങ്ങിയ വർദ്ധന' },
    'מינימום פרות בתור': { en: 'Minimum cows in queue', th: 'จำนวนวัวขั้นต่ำในคิว', ml: 'ക്യൂവിലെ ചുരുങ്ങിയ പശുക്കൾ' },
    'מכסת פרות חמורות בדחוף': { en: 'Severe urgent cows quota', th: 'โควตาวัวอาการรุนแรงเร่งด่วน', ml: 'ഗുരുതര അടിയന്തര ക്വാട്ട' },
    'מכסת פרות בעלייה חדה': { en: 'Sharp rise cows quota', th: 'โควตาวัวคะแนนพุ่งเร็ว', ml: 'വേഗത്തിലുള്ള വർദ്ധന ക്വാട്ട' },
    'עלייה מינימלית למסלול מגמה': { en: 'Min rise for trend track', th: 'การเพิ่มขึ้นขั้นต่ำสำหรับแนวโน้ม', ml: 'ട്രെൻഡ് ട്രാക്ക് ചുരുങ്ങിയ വർദ്ധന' },
    'תיעוד טילוף': { en: 'Hoof Trim Entry', th: 'บันทึกการตัดแต่งกีบ', ml: 'ഹൂഫ് ട്രിം രേഖപ്പെടുത്തൽ' },
    '▶ קודמת': { en: '◀ Prev', th: '◀ ก่อนหน้า', ml: '◀ മുമ്പത്തെ' },
    'הבאה ◀': { en: 'Next ▶', th: 'ถัดไป ▶', ml: 'അടുത്തത് ▶' },
    'קודמת': { en: 'Prev', th: 'ก่อนหน้า', ml: 'മുമ്പത്തെ' },
    'ממצא קודם:': { en: 'Previous finding:', th: 'ผลตรวจครั้งก่อน:', ml: 'മുൻ പരിശോധന:' },
    'ממצאים:': { en: 'Findings:', th: 'อาการที่พบ:', ml: 'കണ്ടെത്തലുകൾ:' },
    'טיפול:': { en: 'Treatment:', th: 'การรักษา:', ml: 'ചികിത്സ:' },
    'טלף כפולה': { en: 'Double Sole', th: 'พื้นกีบซ้อน', ml: 'ഡബിൾ സോൾ' },
    'פנריציום': { en: 'Foot Rot', th: 'กีบเน่าอักเสบ', ml: 'ഫുട്ട് റോട്ട്' },
    'אבסס': { en: 'Abscess', th: 'ฝีที่กีบ', ml: 'പഴുപ്പ്' },
    'כיב': { en: 'Sole Ulcer', th: 'แผลหลุมที่กีบ', ml: 'അൾസർ' },
    'פרט ממצא אחר...': { en: 'Describe other finding...', th: 'ระบุอาการอื่นที่พบ...', ml: 'മറ്റ് വിവരങ്ങൾ...' },
    'אבחנות נעה (875)': { en: 'NOA Diagnoses (875)', th: 'รหัสวินิจฉัย NOA (875)', ml: 'NOA രോഗനിർണയം (875)' },
    'בחר אבחנת נעה (טבלה 875)': { en: 'Select NOA Diagnosis (Table 875)', th: 'เลือกการวินิจฉัย NOA (ตาราง 875)', ml: 'NOA രോഗനിർണയം തിരഞ്ഞെടുക്കുക' },
    'אין אבחנות תואמות': { en: 'No matching diagnoses', th: 'ไม่พบการวินิจฉัยที่ตรงกัน', ml: 'അനുയോജ്യമായവയില്ല' },
    'תאריך טילוף': { en: 'Trim Date', th: 'วันที่ตัดแต่งกีบ', ml: 'ട്രിം തീയതി' },
    'מעקב חוזר (+7 ימים)': { en: 'Follow-up (+7 days)', th: 'ติดตามผล (+7 วัน)', ml: 'ഫോളോ-അപ്പ് (+7 ദിവസം)' },
    'מומלץ אנטיביוטיקה': { en: 'Antibiotic Rec.', th: 'แนะนำยาปฏิชีวนะ', ml: 'ആന്റിബയോട്ടിക് നിർദ്ദേശം' },
    'תאריך יעד למעקב': { en: 'Follow-up Due Date', th: 'วันที่นัดติดตามผล', ml: 'ഫോളോ-അപ്പ് തീയതി' },
    'הערות כלליות לטילוף...': { en: 'General trim notes...', th: 'หมายเหตุทั่วไปการตัดแต่งกีบ...', ml: 'പൊതുവായ കുറിപ്പുകൾ...' },
    'ללא קבוצה': { en: 'No Group', th: 'ไม่มีกลุ่ม', ml: 'ഗ്രൂപ്പില്ല' },
    'לא תועד': { en: 'Not recorded', th: 'ยังไม่บันทึก', ml: 'രേഖപ്പെടുത്തിയില്ല' },
    'ייבוא': { en: 'Import', th: 'นำเข้า', ml: 'ഇറക്കുമതി' },
    'סיום': { en: 'Done', th: 'เสร็จสิ้น', ml: 'പൂർത്തിയായി' },
    'כניסה לטילוף ומעקב': { en: 'Sign in to Hoof Care', th: 'เข้าสู่ระบบดูแลกีบ', ml: 'ഹൂഫ് കെയറിലേക്ക് ലോഗിൻ ചെയ്യുക' },
    'רפת גורפינקל': { en: 'Gurfinkel Farm', th: 'ฟาร์มกูร์ฟิงเคล', ml: 'ഗുർഫിങ്കൽ ഫാം' },
    'אבידן יובל – באר טוביה': { en: 'Avidan Farm', th: 'ฟาร์มอาวิดัน', ml: 'അവിദാൻ ഫാം' },
    'פיטום': { en: 'Fattening', th: 'วัวขุน', ml: 'ഫാറ്റനിംഗ്' },
    'יבשות': { en: 'Dry Cows', th: 'วัวแห้งนม', ml: 'ഡ്രൈ പശുക്കൾ' },
    'עגלות': { en: 'Heifers', th: 'วัวสาว', ml: 'കിടാരികൾ' },
    'יונקיה': { en: 'Calves', th: 'ลูกวัว', ml: 'കന്നുകുട്ടികൾ' },
    'הכנה להמלטה': { en: 'Close-Up / Pre-Calving', th: 'วัวใกล้คลอด', ml: 'പ്രസവത്തിന് മുമ്പ്' },
    'חולבות': { en: 'Milking', th: 'วัวรีดนม', ml: 'കറവ' },
    'אחר': { en: 'Other', th: 'อื่นๆ', ml: 'മറ്റുള്ളവ' },
    'מקור': { en: 'Source', th: 'แหล่งที่มา', ml: 'ഉറവിടം' },
    'קב.': { en: 'Grp', th: 'กลุ่ม', ml: 'ഗ്രൂപ്പ്' },
    'קדמית שמאל': { en: 'Front Left', th: 'หน้าซ้าย', ml: 'മുൻ ഇടത്' },
    'קדמית ימין': { en: 'Front Right', th: 'หน้าขวา', ml: 'മുൻ വലത്' },
    'אחורית שמאל': { en: 'Back Left', th: 'หลังซ้าย', ml: 'പിൻ ഇടത്' },
    'אחורית ימין': { en: 'Back Right', th: 'หลังขวา', ml: 'പിൻ വലത്' },
    'סיים ושמור טילוף': { en: 'Finish & Save Trim', th: 'บันทึกการตัดแต่งกีบ', ml: 'സംരക്ഷിക്കുക' },
    'שגר ל־NOA Outbox לאישור': { en: 'Queue to NOA Outbox', th: 'ส่งไปยัง NOA Outbox', ml: 'NOA Outbox-ലേക്ക് അയയ്ക്കുക' },
    'טולפה': { en: 'Trimmed', th: 'ตัดแต่งแล้ว', ml: 'ട്രിം ചെയ്തു' },
    'חבישה': { en: 'Bandage', th: 'พันผ้า', ml: 'ബാൻഡേജ്' },
    'ספריי': { en: 'Spray', th: 'สเปรย์', ml: 'സ്പ്രേ' },
    'סנדל': { en: 'Block', th: 'ติดบล็อก', ml: 'ബ്ലോക്ക്' },
    'טילוף': { en: 'Trimming', th: 'ตัดแต่งกีบ', ml: 'ട്രിമ്മിംഗ്' },
    'תקין': { en: 'OK', th: 'ปกติ', ml: 'സാധാരണ' },
    'בעיה': { en: 'Problem', th: 'มีปัญหา', ml: 'പ്രശ്നം' },
    'מועמדות היום': { en: "Today's Candidates", th: 'วัวรอผสมวันนี้', ml: 'ഇന്നത്തെ പശുക്കൾ' },
    'שידוכים והגדרות': { en: 'Mating & Settings', th: 'จับคู่ & ตั้งค่า', ml: 'മേറ്റിംഗ് & ക്രമീകരണങ്ങൾ' },
    'היסטוריית ביקורים': { en: 'Visit History', th: 'ประวัติการเยี่ยม', ml: 'സന്ദർശന ചരിത്രം' },
    'היסטוריה': { en: 'History', th: 'ประวัติ', ml: 'ചരിത്രം' },
    'ליווי רופא': { en: 'Vet Walk', th: 'เดินตรวจ', ml: 'ഡോക്ടർ വാക്ക്' },
    'פרות לביקור': { en: 'Visit Cows', th: 'วัวในคิว', ml: 'പശുക്കൾ' },
    'קשירה': { en: 'Binding', th: 'ผูกวัว', ml: 'കെട്ടൽ' },
    'סיכום': { en: 'Summary', th: 'สรุป', ml: 'സംഗ്രഹം' },
    'הודעה': { en: 'Message', th: 'ข้อความ', ml: 'സന്ദേശം' },
    'למזריע': { en: 'Inseminate', th: 'ผสมเทียม', ml: 'ബീജസങ്കലനം' },
    'מזריע': { en: 'Inseminator', th: 'ผสมเทียม', ml: 'ഇൻസെമിനേറ്റർ' },
    'רשימת פרות לביקור': { en: 'Visit Cow Roster', th: 'รายชื่อวัวตรวจเยี่ยม', ml: 'സന്ദർശന പശു പട്ടിക' },
    'דף להליכה עם הרופא': { en: 'Doctor Walk Sheet', th: 'ใบเดินตรวจกับหมอ', ml: 'ഡോക്ടർ വാക്ക് ഷീറ്റ്' },
    'סיכום הביקור': { en: 'Visit Summary', th: 'สรุปการเยี่ยม', ml: 'സന്ദർശന സംഗ്രഹം' },
    'ביקור וטרינר': { en: 'Vet Visit', th: 'ตรวจเยี่ยมสัตวแพทย์', ml: 'വെറ്റ് സന്ദർശനം' },
    'קשירת פרות': { en: 'Tie-Up / Binding', th: 'ผูกวัว', ml: 'പശുക്കളെ കെട്ടൽ' },
    'הזנה ידנית לנעה': { en: 'NOA Manual Entry', th: 'ป้อนข้อมูล NOA', ml: 'NOA മാന്വൽ എൻട്രി' },
    'טבלת הזנה לנעה': { en: 'NOA Entry Table', th: 'ตารางป้อน NOA', ml: 'NOA എൻട്രി പട്ടിക' },
    'הזנה לנעה': { en: 'Feed to NOA', th: 'ส่งข้อมูล NOA', ml: 'NOA-ലേക്ക് നൽകുക' },
    'פרות בביקור פעיל': { en: 'Cows in Active Visit', th: 'วัวในการเยี่ยมที่เปิดอยู่', ml: 'സജീവ സന്ദർശനത്തിലെ പശുക്കൾ' },
    'זימון חוזר ממתין': { en: 'Pending Follow-ups', th: 'นัดตรวจซ้ำรอดำเนินการ', ml: 'കാത്തിരിക്കുന്ന ഫോളോ-അപ്പുകൾ' },
    'פרות לזימון חוזר': { en: 'Follow-up Cows', th: 'วัวนัดตรวจซ้ำ', ml: 'ഫോളോ-അപ്പ് പശുക്കൾ' },
    'פרות במצוקה': { en: 'Distress Cows', th: 'วัวมีอาการผิดปกติ', ml: 'അസ്വസ്ഥതയുള്ള പശുക്കൾ' },
    'זימון חוזר': { en: 'Follow-ups', th: 'นัดตรวจซ้ำ', ml: 'ഫോളോ-അപ്പ്' },
    'ביקורים שהסתיימו': { en: 'Completed Visits', th: 'การเยี่ยมที่เสร็จแล้ว', ml: 'പൂർത്തിയായ സന്ദർശനങ്ങൾ' },
    'ביקורים שבוצעו': { en: 'Past Visits', th: 'การเยี่ยมที่ผ่านมา', ml: 'മുൻ സന്ദർശനങ്ങൾ' },
    'ביקור פעיל / מתוכנן': { en: 'Active / Planned Visit', th: 'การเยี่ยมที่เปิดอยู่', ml: 'സജീവ സന്ദർശനം' },
    'ביקור פעיל': { en: 'Active Visit', th: 'การเยี่ยมที่เปิดอยู่', ml: 'സജീവ സന്ദർശനം' },
    'היכנס לביקור': { en: 'Open Visit', th: 'เข้าสู่การเยี่ยม', ml: 'സന്ദർശനം തുറക്കുക' },
    'ביקור חדש': { en: 'New Visit', th: 'สร้างการเยี่ยมใหม่', ml: 'പുതിയ സന്ദർശനം' },
    'פתח ביקור חדש': { en: 'Open New Visit', th: 'เปิดการเยี่ยมใหม่', ml: 'പുതിയ സന്ദർശനം തുറക്കുക' },
    'סיים וסגור ביקור': { en: 'Finish & Close Visit', th: 'เสร็จสิ้นและปิดการเยี่ยม', ml: 'സന്ദർശനം പൂർത്തിയാക്കുക' },
    'סיים ביקור': { en: 'Close Visit', th: 'ปิดการเยี่ยม', ml: 'സന്ദർശനം അവസാനിപ്പിക്കുക' },
    'לכל הביקורים': { en: 'All Visits', th: 'การเยี่ยมทั้งหมด', ml: 'എല്ലാ സന്ദർശനങ്ങളും' },
    'מזריע שטח': { en: 'Field Inseminator', th: 'ผู้ผสมเทียม', ml: 'ഇൻസെമിനേറ്റർ' },
    'אפליקציית מזריע': { en: 'Inseminator App', th: 'แอปผสมเทียม', ml: 'ഇൻസെമിനേറ്റർ ആപ്പ്' },
    'הכנס לביקור מזריע': { en: 'Enter Insem Visit', th: 'เพิ่มเข้าคิวผสมเทียม', ml: 'സന്ദർശനത്തിൽ ചേർക്കുക' },
    'בביקור מזריע': { en: 'In Visit', th: 'อยู่ในคิวแล้ว', ml: 'സന്ദർശനത്തിൽ' },
    'דף הודעה למזריע': { en: 'Inseminator Message', th: 'ส่งข้อความถึงผู้ผสมเทียม', ml: 'സന്ദേശ പേജ്' },
    'דף קשירה': { en: 'Binding Sheet', th: 'หน้าผูกวัว', ml: 'കെട്ടൽ പേജ്' },
    'דף למזריע': { en: 'Inseminator Work', th: 'หน้างานผสมเทียม', ml: 'ഇൻസെമിനേറ്റർ വർക്ക്' },
    'הדפסת המלצות': { en: 'Print Sheet', th: 'พิมพ์ใบแนะนำ', ml: 'പ്രിന്റ് ഷീറ്റ്' },
    'נתפסו ולא רלוונטיות': { en: 'Caught & Irrelevant', th: 'จับได้แต่ไม่พร้อม', ml: 'പിടിച്ചതും ആവശ്യമില്ലാത്തതും' },
    'מערכת שידוכים וניהול פרים': { en: 'Mating & Bulls System', th: 'ระบบจับคู่ผสมพันธุ์', ml: 'മേറ്റിംഗ് & ബുൾ സിസ്റ്റം' },
    'מערכת שידוכים': { en: 'Mating System', th: 'ระบบจับคู่', ml: 'മേറ്റിംഗ് സിസ്റ്റം' },
    'שידוכים וניהול פרים': { en: 'Mating & Bulls', th: 'จับคู่และพ่อพันธุ์', ml: 'മേറ്റിംഗ് & ബുൾസ്' },
    'כרטיס פרה רשמי': { en: 'Official Cow Card', th: 'บัตรข้อมูลวัว', ml: 'ഔദ്യോഗിക പശു കാർഡ്' },
    'כרטיס פרה': { en: 'Cow Card', th: 'ข้อมูลวัว', ml: 'പശു കാർഡ്' },
    'כרטיס מלא': { en: 'Full Card', th: 'ข้อมูลทั้งหมด', ml: 'പൂർണ്ണ കാർഡ്' },
    'מצב שידוכים וגנטיקה': { en: 'Mating & Genetics', th: 'พันธุกรรมและจับคู่', ml: 'ജനിതകവും മേറ്റിംഗും' },
    'מצב וטרינר': { en: 'Vet Mode', th: 'โหมดสัตวแพทย์', ml: 'വെറ്റ് മോഡ്' },
    'מצב מזריע': { en: 'Insem Mode', th: 'โหมดผสมเทียม', ml: 'ഇൻസെം മോഡ്' },
    'מצב טיפולים והזרקות': { en: 'Treatments Mode', th: 'โหมดฉีดยา', ml: 'ചികിത്സാ മോഡ്' },
    'טיפולים והזרקות': { en: 'Treatments', th: 'การรักษาและฉีดยา', ml: 'ചികിത്സകൾ' },
    'רשימת מועמדות להזרעה': { en: 'Insemination Candidates', th: 'รายการวัวรอผสมเทียม', ml: 'ഇൻസെമിനേഷൻ പട്ടിക' },
    'רשימת ביקורי מזריע': { en: 'Insemination Visits', th: 'รายการเยี่ยมผสมเทียม', ml: 'സന്ദർശന പട്ടിക' },
    'אפליקציות': { en: 'Apps', th: 'แอปทั้งหมด', ml: 'ആപ്പുകൾ' },
    'התקן אפליקציה': { en: 'Install App', th: 'ติดตั้งแอป', ml: 'ആപ്പ് ഇൻസ്റ്റാൾ' },
    'פורטל': { en: 'Portal', th: 'หน้าหลักระบบ', ml: 'പോർട്ടൽ' },
    'ראשי': { en: 'Home', th: 'หน้าแรก', ml: 'ഹോം' },
    'דף ראשי': { en: 'Home', th: 'หน้าแรก', ml: 'ഹോം' },
    'הצג פרות': { en: 'Show Cows', th: 'แสดงวัว', ml: 'പശുക്കളെ കാണിക്കുക' },
    'הסתר פרות': { en: 'Hide Cows', th: 'ซ่อนวัว', ml: 'മറയ്ക്കുക' },
    'פר מומלץ': { en: 'Rec. Bull', th: 'พ่อพันธุ์แนะนำ', ml: 'ശുപാർശ കാള' },
    'פר בשר': { en: 'Beef Bull', th: 'พ่อพันธุ์เนื้อ', ml: 'ബീഫ് കാള' },
    'שיאון': { en: 'Sion', th: 'Sion', ml: 'Sion' },
    'פריון': { en: 'Prion', th: 'Prion', ml: 'Prion' },
    'הוזרעה': { en: 'Inseminated', th: 'ผสมเทียมแล้ว', ml: 'ബീജസങ്കലനം ചെയ്തു' },
    'לא הוזרעה': { en: 'Not Insem.', th: 'ไม่ได้ผสม', ml: 'ചെയ്തില്ല' },
    'נתפסו בקשירה': { en: 'Caught', th: 'ผูกแล้ว', ml: 'കെട്ടി' },
    'נתפסה': { en: 'Caught', th: 'ผูกแล้ว', ml: 'പിടിച്ചു' },
    'ממתינות לתפיסה': { en: 'Waiting', th: 'รอผูก', ml: 'കാത്തിരിക്കുന്നു' },
    'ממתינות': { en: 'Pending', th: 'รอดำเนินการ', ml: 'കാത്തിരിക്കുന്നു' },
    'ממתינה': { en: 'Pending', th: 'รอ', ml: 'കാത്തിരിക്കുന്നു' },
    'הסתיים': { en: 'Completed', th: 'เสร็จแล้ว', ml: 'പൂർത്തിയായി' },
    'פעיל': { en: 'Active', th: 'เปิดอยู่', ml: 'സജീവം' },
    'פתוח': { en: 'Open', th: 'เปิด', ml: 'തുറന്നത്' },
    'הכל': { en: 'All', th: 'ทั้งหมด', ml: 'എല്ലാം' },
    'טופל': { en: 'Done', th: 'เสร็จแล้ว', ml: 'കഴിഞ്ഞു' },
    'לטיפול': { en: 'To Do', th: 'รอตรวจ', ml: 'ചെയ്യാനുള്ളത്' },
    'בדוק': { en: 'Examine', th: 'ตรวจ', ml: 'പരിശോധിക്കുക' },
    'עדכן': { en: 'Update', th: 'อัปเดต', ml: 'അപ്‌ഡേറ്റ്' },
    'הדפסה': { en: 'Print', th: 'พิมพ์', ml: 'പ്രിന്റ്' },
    'הדפס': { en: 'Print', th: 'พิมพ์', ml: 'പ്രിന്റ്' },
    'הוסף פרה לביקור': { en: 'Add Cow to Visit', th: 'เพิ่มวัวเข้าคิว', ml: 'പശുവിനെ ചേർക്കുക' },
    'מספר פרה': { en: 'Cow #', th: 'เบอร์วัว', ml: 'പശു നമ്പർ' },
    'קבוצה': { en: 'Group', th: 'กลุ่ม', ml: 'ഗ്രൂപ്പ്' },
    'סיבת ביקור': { en: 'Reason', th: 'สาเหตุ', ml: 'കാരണം' },
    'סיבת זימון': { en: 'Reason', th: 'สาเหตุ', ml: 'കാരണം' },
    'תחלובה': { en: 'Lact.', th: 'ท้องที่', ml: 'പ്രസവം' },
    'בתחלובה': { en: 'DIM', th: 'วันให้นม', ml: 'DIM' },
    'הריון': { en: 'Preg.', th: 'ตั้งท้อง', ml: 'ഗർഭം' },
    'הזרעה': { en: 'Insem.', th: 'ผสมเทียม', ml: 'ബീജസങ്കലനം' },
    'אבחנה': { en: 'Diagnosis', th: 'การวินิจฉัย', ml: 'രോഗനിർണയം' },
    'טיפול': { en: 'Treatment', th: 'การรักษา', ml: 'ചികിത്സ' },
    'תרופה': { en: 'Drug', th: 'ยา', ml: 'മരുന്ന്' },
    'סטטוס': { en: 'Status', th: 'สถานะ', ml: 'നില' },
    'פעולות': { en: 'Actions', th: 'การดำเนินการ', ml: 'പ്രവർത്തനങ്ങൾ' },
    'פעולה': { en: 'Action', th: 'จัดการ', ml: 'പ്രവർത്തി' },
    'תעד 4 רגליים': { en: 'Record 4 Legs', th: 'บันทึก 4 ขา', ml: '4 കാൽ രേഖപ്പെടുത്തുക' },
    'טבלה': { en: 'Table', th: 'ตาราง', ml: 'പട്ടിക' },
    'תאריך הביקור': { en: 'Visit Date', th: 'วันที่เยี่ยม', ml: 'തീയതി' },
    'מגמת ניידות': { en: 'Mobility Trend', th: 'แนวโน้มการเดิน', ml: 'ചലന പ്രവണത' },
    'עולה בהדרגה': { en: 'Gradual rise', th: 'เพิ่มขึ้นทีละน้อย', ml: 'പതുക്കെ ഉയരുന്നു' },
    'עולה חזק': { en: 'Sharp rise', th: 'พุ่งขึ้นเร็ว', ml: 'വേഗത്തിൽ ഉയരുന്നു' },
    'מעל 70': { en: 'Over 70', th: 'เกิน 70', ml: '70-ന് മുകളിൽ' },
    'יציב': { en: 'Stable', th: 'คงที่', ml: 'സ്ഥിരം' },
    'יורד': { en: 'Decreasing', th: 'ลดลง', ml: 'കുറയുന്നു' },
    'תאריך': { en: 'Date', th: 'วันที่', ml: 'തീയതി' },
    'הערות': { en: 'Notes', th: 'หมายเหตุ', ml: 'കുറിപ്പുകൾ' },
    'פרות': { en: 'Cows', th: 'วัว', ml: 'പശുക്കൾ' },
    'פרה': { en: 'Cow', th: 'วัว', ml: 'പശു' },
    'קשירה': { en: 'Binding', th: 'ผูกวัว', ml: 'കെട്ടൽ' },
    'שמור': { en: 'Save', th: 'บันทึก', ml: 'സേവ്' },
    'ביטול': { en: 'Cancel', th: 'ยกเลิก', ml: 'റദ്ദാക്കുക' },
    'סגור': { en: 'Close', th: 'ปิด', ml: 'അടയ്ക്കുക' },
    'הסר': { en: 'Remove', th: 'ลบ', ml: 'നീക്കം ചെയ്യുക' },
    'כניסה': { en: 'Sign In', th: 'เข้าสู่ระบบ', ml: 'ലോഗിൻ' },
    'רענן': { en: 'Refresh', th: 'รีเฟรช', ml: 'പുതുക്കുക' },
    'אבטחה וניהול גישה': { en: 'Security & Access', th: 'ความปลอดภัยและการเข้าถึง', ml: 'സുരക്ഷയും ആക്‌സസും' },
    'אבטחה': { en: 'Security', th: 'ความปลอดภัย', ml: 'സുരക്ഷ' },
  };

  const DICT_KEYS = Object.keys(DICT).sort((a, b) => b.length - a.length);

  const PATTERNS = [
    {
      re: /עלייה חדה של\s*([+-]?\d+(?:\.\d+)?)\s*נק['׳]?\s*ב-(\d+)\s*ימים/g,
      en: 'Sharp rise of $1 pts in $2d',
      th: 'พุ่งขึ้นเร็ว $1 คะแนนใน $2 วัน',
      ml: '$2 ദിവസത്തിൽ $1 പോയിന്റ് വർദ്ധന',
    },
    {
      re: /ציון גבוה\s*\(([^)]+)\)/g,
      en: 'High score ($1)',
      th: 'คะแนนสูง ($1)',
      ml: 'ഉയർന്ന സ്കോർ ($1)',
    },
    {
      re: /השלמה לתור\s*\(([^)]+)\)/g,
      en: 'Queue fill ($1)',
      th: 'เติมเข้าคิว ($1)',
      ml: 'ക്യൂ പൂരകം ($1)',
    },
    {
      re: /בשיפור\s*\(([^)]+)\)/g,
      en: 'Improving ($1)',
      th: 'ดีขึ้น ($1)',
      ml: 'മെച്ചപ്പെടുന്നു ($1)',
    },
    {
      re: /ניידות\s+(\d+(?:\.\d+)?)\s*·\s*לא דחוף/g,
      en: 'Mobility $1 · Not urgent',
      th: 'การเดิน $1 · ไม่เร่งด่วน',
      ml: 'ചലനം $1 · അടിയന്തരമല്ല',
    },
    {
      re: /טופלה ב-([\d-]+)\s*\(לפני\s*(\d+)\s*י['׳]?\)/g,
      en: 'Trimmed $1 ($2d ago)',
      th: 'ตัดแต่งเมื่อ $1 ($2 วันที่แล้ว)',
      ml: 'ട്രിം ചെയ്തത് $1 ($2 ദിവസം മുമ്പ്)',
    },
    {
      re: /תאריך CattleEye אחרון:\s*([\d-]+)\s*·\s*נתונים חיים מ-BakAI-II/g,
      en: 'Latest CattleEye: $1 · Live BakAI-II Data',
      th: 'CattleEye ล่าสุด: $1 · ข้อมูลสดจาก BakAI-II',
      ml: 'ഏറ്റവും പുതിയ CattleEye: $1 · തത്സമയ BakAI-II',
    },
    {
      re: /\((\d+)\s*דחוף\)/g,
      en: '($1 urgent)',
      th: '(เร่งด่วน $1)',
      ml: '($1 അടിയന്തരം)',
    },
    {
      re: /(\d+)\s*עם ממצאים/g,
      en: '$1 with findings',
      th: 'พบปัญหา $1',
      ml: '$1 പ്രശ്നങ്ങൾ',
    },
    {
      re: /(\d+)\s*\/\s*(\d+)\s*טולפו/g,
      en: '$1/$2 trimmed',
      th: 'ตัดแต่งแล้ว $1/$2',
      ml: '$1/$2 ട്രിം ചെയ്തു',
    },
    {
      re: /טילוף אחרון:\s*([^\s·]+)/g,
      en: 'Last trim: $1',
      th: 'ตัดแต่งล่าสุด: $1',
      ml: 'അവസാന ട്രിം: $1',
    },
    {
      re: /יעד:\s*([^\s]+)/g,
      en: 'Due: $1',
      th: 'กำหนด: $1',
      ml: 'ലക്ഷ്യം: $1',
    },
    {
      re: /\((\d+)י['׳]\)/g,
      en: '($1d)',
      th: '($1 วัน)',
      ml: '($1 ദിവസം)',
    },
    {
      re: /(\d+)\s*פרות/g,
      en: '$1 cows',
      th: '$1 ตัว',
      ml: '$1 പശുക്കൾ',
    },
  ];
  const ORIG_TEXT = new WeakMap();
  const ORIG_ATTR = new WeakMap();
  const ORIG_TITLE = new WeakMap();
  let _observer = null;
  let _applying = false;

  function normalizeLang(raw) {
    const s = String(raw || '').trim().toLowerCase();
    if (s === '1' || s === 'en') return 'en';
    if (s === '2' || s === 'th') return 'th';
    if (s === '3' || s === 'ml') return 'ml';
    return 'he';
  }

  function getLang() {
    try {
      return normalizeLang(
        localStorage.getItem('bakai_lang') ||
        localStorage.getItem('bakai_app_lang') ||
        localStorage.getItem('app_lang') ||
        'he'
      );
    } catch {
      return 'he';
    }
  }

  function translateString(str, lang) {
    if (!str || lang === 'he') return str;
    if (!/[\u0590-\u05FF]/.test(str)) return str;
    let out = str;
    for (let i = 0; i < PATTERNS.length; i++) {
      const p = PATTERNS[i];
      if (p[lang]) out = out.replace(p.re, p[lang]);
    }
    for (let i = 0; i < DICT_KEYS.length; i++) {
      const k = DICT_KEYS[i];
      if (out.indexOf(k) !== -1) {
        const rep = DICT[k][lang];
        if (rep) out = out.split(k).join(rep);
      }
    }
    return out;
  }

  function translateDom(lang) {
    if (_applying || !document.body) return;
    _applying = true;
    try {
      const opt = OPTIONS.find(o => o.code === lang) || OPTIONS[0];
      document.documentElement.dir = opt.dir;
      document.documentElement.lang = opt.code;

      const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT, null);
      let node;
      while ((node = walker.nextNode())) {
        const p = node.parentElement;
        if (!p) continue;
        const tag = p.tagName;
        if (tag === 'SCRIPT' || tag === 'STYLE' || tag === 'TEXTAREA' || p.closest('.bakai-lang-bar')) continue;
        const cur = node.nodeValue;
        if (!cur || !cur.trim()) continue;
        if (!ORIG_TEXT.has(node)) {
          ORIG_TEXT.set(node, cur);
        }
        const orig = ORIG_TEXT.get(node);
        const nextVal = lang === 'he' ? orig : translateString(orig, lang);
        if (node.nodeValue !== nextVal) {
          node.nodeValue = nextVal;
        }
      }

      document.querySelectorAll('input[placeholder]').forEach(el => {
        if (!ORIG_ATTR.has(el)) ORIG_ATTR.set(el, el.getAttribute('placeholder'));
        const orig = ORIG_ATTR.get(el);
        const nextPh = lang === 'he' ? orig : translateString(orig, lang);
        if (el.getAttribute('placeholder') !== nextPh) el.setAttribute('placeholder', nextPh);
      });

      document.querySelectorAll('[title]').forEach(el => {
        if (el.closest('.bakai-lang-bar')) return;
        if (!ORIG_TITLE.has(el)) ORIG_TITLE.set(el, el.getAttribute('title'));
        const orig = ORIG_TITLE.get(el);
        const nextT = lang === 'he' ? orig : translateString(orig, lang);
        if (el.getAttribute('title') !== nextT) el.setAttribute('title', nextT);
      });
    } finally {
      _applying = false;
    }
  }

  function ensureStyles() {
    if (document.getElementById('bakaiLangBarStyle')) return;
    const st = document.createElement('style');
    st.id = 'bakaiLangBarStyle';
    st.textContent = `
      .bakai-lang-bar {
        display: inline-flex; align-items: center; gap: 2px;
        background: #E7EEF6; border: 1px solid #D6DFEA; border-radius: 9px;
        padding: 2px 3px; direction: ltr; flex-shrink: 0;
      }
      .bakai-lang-bar svg { width: 14px; height: 14px; color: #1B365D; margin: 0 3px; flex-shrink: 0; }
      .bakai-lang-btn {
        border: none; background: transparent; color: #1B365D;
        font-size: 11px; font-weight: 800; line-height: 1;
        padding: 5px 7px; border-radius: 6px; cursor: pointer;
        transition: background-color 0.14s, color 0.14s;
      }
      .bakai-lang-btn:hover { background: rgba(37,99,235,0.12); }
      .bakai-lang-btn.active { background: #1B365D; color: #ffffff; }
      @media print { .bakai-lang-bar { display: none !important; } }
    `;
    document.head.appendChild(st);
  }

  function updateButtons(lang) {
    document.querySelectorAll('.bakai-lang-btn').forEach(btn => {
      const act = btn.dataset.lang === lang;
      btn.classList.toggle('active', act);
      btn.setAttribute('aria-pressed', act ? 'true' : 'false');
    });
  }

  function setLang(raw) {
    const code = normalizeLang(raw);
    const opt = OPTIONS.find(o => o.code === code) || OPTIONS[0];
    try {
      localStorage.setItem('bakai_lang', code);
      localStorage.setItem('bakai_app_lang', code);
      localStorage.setItem('app_lang', String(opt.idx));
      localStorage.setItem('bakai_inj_lang', code);
    } catch {}
    updateButtons(code);
    // Reset cached originals if needed? Keep WeakMap on existing nodes; new nodes record fresh Hebrew!
    translateDom(code);
    window.dispatchEvent(new CustomEvent('bakai-lang-change', { detail: { lang: code } }));
  }

  function mountBar() {
    ensureStyles();
    if (document.querySelector('.bakai-lang-bar')) {
      updateButtons(getLang());
      return;
    }
    const host =
      document.getElementById('bakaiLangBarHost') ||
      document.querySelector('.hdr-tools') ||
      document.querySelector('.topbar-actions') ||
      document.querySelector('.search-bar') ||
      document.querySelector('.topbar > div:last-child');
    if (!host) return;

    const bar = document.createElement('div');
    bar.className = 'bakai-lang-bar notranslate no-print';
    bar.setAttribute('translate', 'no');
    bar.setAttribute('dir', 'ltr');
    bar.setAttribute('role', 'group');
    bar.setAttribute('aria-label', 'Language selector');
    bar.innerHTML =
      '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="10"/><line x1="2" y1="12" x2="22" y2="12"/><path d="M12 2a15.3 15.3 0 0 1 4 10 15.3 15.3 0 0 1-4 10 15.3 15.3 0 0 1-4-10 15.3 15.3 0 0 1 4-10z"/></svg>' +
      OPTIONS.map(o => `<button type="button" translate="no" class="bakai-lang-btn notranslate" data-lang="${o.code}">${o.label}</button>`).join('');

    bar.querySelectorAll('.bakai-lang-btn').forEach(btn => {
      btn.addEventListener('click', function () {
        setLang(this.dataset.lang);
      });
    });

    // Place right after font-btns if present, otherwise first inside host tools
    const fontBtns = host.querySelector('.font-btns');
    if (fontBtns && fontBtns.nextSibling) host.insertBefore(bar, fontBtns.nextSibling);
    else if (fontBtns) host.appendChild(bar);
    else host.insertBefore(bar, host.firstChild);

    const cur = getLang();
    updateButtons(cur);
    if (cur !== 'he') translateDom(cur);

    if (!_observer) {
      let timer = null;
      _observer = new MutationObserver(() => {
        if (_applying) return;
        const l = getLang();
        if (l === 'he') return;
        if (timer) clearTimeout(timer);
        timer = setTimeout(() => translateDom(getLang()), 20);
      });
      _observer.observe(document.body, { childList: true, subtree: true });
    }
  }

  window.getBakaiLang = getLang;
  window.setBakaiLang = setLang;
  window.translateBakaiDom = function () { translateDom(getLang()); };
  window.trBakaiText = function (str) { return translateString(String(str || ''), getLang()); };

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', mountBar);
  } else {
    mountBar();
  }
})();
