/* BakAI-II Shared 4-Language Bar (עב | EN | ไท | മ) matching BakAI-1 UX
 * Auto-mounts into app headers and translates UI text safely without breaking event handlers.
 */
(function () {
  const OPTIONS = [
    { code: 'he', idx: 0, label: 'עב', dir: 'rtl' },
    { code: 'en', idx: 1, label: 'EN', dir: 'ltr' },
    { code: 'th', idx: 2, label: 'ไท', dir: 'ltr' },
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
    'פעולה': { en: 'Action', th: 'จัดการ', ml: 'പ്രവർത്തി' },
    'תאריך הביקור': { en: 'Visit Date', th: 'วันที่เยี่ยม', ml: 'തീയതി' },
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
  const ORIG_TEXT = new WeakMap();
  const ORIG_ATTR = new WeakMap();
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
    let out = str;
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
    bar.className = 'bakai-lang-bar no-print';
    bar.setAttribute('dir', 'ltr');
    bar.setAttribute('role', 'group');
    bar.setAttribute('aria-label', 'Language selector');
    bar.innerHTML =
      '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="10"/><line x1="2" y1="12" x2="22" y2="12"/><path d="M12 2a15.3 15.3 0 0 1 4 10 15.3 15.3 0 0 1-4 10 15.3 15.3 0 0 1-4-10 15.3 15.3 0 0 1 4-10z"/></svg>' +
      OPTIONS.map(o => `<button type="button" class="bakai-lang-btn" data-lang="${o.code}">${o.label}</button>`).join('');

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

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', mountBar);
  } else {
    mountBar();
  }
})();
