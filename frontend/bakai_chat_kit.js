/**
 * BakAI-II Shared Chat Capabilities Module
 * Provides for both index.html and portal_advanced.html:
 * - Copy full message & WhatsApp forwarding formatter
 * - Image attachment: Camera/Gallery/Screenshot picker, Desktop Screen Capture, Clipboard Paste (Ctrl+V), Lightbox
 * - Infinite cross-device synced session history (unlimited days, incremental seq sync, load older history)
 */
(function (global) {
  'use strict';

  const MAX_IMG_DIM = 1280;
  const MAX_ATTACHMENTS = 4;
  const QUIP_ROTATE_MS = 9500;
  const QUIP_FIRST_DELAY_MS = 1500;
  const _dykFactsByFarm = {};
  const _dykInflightByFarm = {};
  const _recentlyShownQuips = [];

  function rememberShownQuip(itemOrTxt) {
    const txt = typeof itemOrTxt === 'string' ? itemOrTxt : (itemOrTxt && itemOrTxt.text) || '';
    if (!txt) return;
    const idx = _recentlyShownQuips.indexOf(txt);
    if (idx >= 0) _recentlyShownQuips.splice(idx, 1);
    _recentlyShownQuips.push(txt);
    while (_recentlyShownQuips.length > 22) _recentlyShownQuips.shift();
  }

  function preloadFarmDidYouKnow(farmId, fetchFn) {
    const fid = String(farmId || '').trim();
    if (!fid || fid.toUpperCase() === 'MAIN') return Promise.resolve([]);
    if (Array.isArray(_dykFactsByFarm[fid]) && _dykFactsByFarm[fid].length) {
      return Promise.resolve(_dykFactsByFarm[fid]);
    }
    if (_dykInflightByFarm[fid]) return _dykInflightByFarm[fid];
    const url = `/api/farms/${encodeURIComponent(fid)}/chat/did-you-know`;
    const req = (typeof fetchFn === 'function'
      ? fetchFn(url)
      : fetch(url, { credentials: 'same-origin' }).then(r => r.ok ? r.json() : {})
    ).then((d) => {
      let list = [];
      if (d && Array.isArray(d.items) && d.items.length) {
        list = d.items.filter(x => x && x.text).map(x => ({ text: String(x.text) }));
      } else if (d && Array.isArray(d.facts)) {
        list = d.facts.filter(Boolean).map(t => ({ text: String(t) }));
      }
      if (list.length) _dykFactsByFarm[fid] = list;
      return list;
    }).catch(() => []).finally(() => {
      delete _dykInflightByFarm[fid];
    });
    _dykInflightByFarm[fid] = req;
    return req;
  }
  global.__bakaiPreloadFarmDidYouKnow = preloadFarmDidYouKnow;

  const GENERAL_DAIRY_DYK = [
    '💡 הידעת? כדי לייצר ליטר חלב אחד בלבד, זורמים דרך העטין של הפרה כ־400 עד 500 ליטר דם!',
    '💡 הידעת? פרה בוגרת מעלה גרה כ־7 עד 9 שעות ביממה ומייצרת כ־150 ליטר רוק ביום ששומר על חומציות תקינה בכרס.',
    '💡 הידעת? הפרה הישראלית מחזיקה בשיא העולמי בתנובת חלב ורכיבי שומן וחלבון לפרה — הודות לטיפוח גנטי וממשק הזנה מדויק.',
    '💡 הידעת? שדה הראייה של פרה הוא כמעט פנורמי — כ־300 מעלות סביבה — ולכן תנועה פתאומית מאחוריה מפתיעה אותה מיד.',
    '💡 הידעת? פרה בשיא התחלובה שותה בין 110 ל־160 ליטר מים ביממה — ובימי שרב אפילו יותר!',
    '💡 הידעת? נפח הכרס של פרה בוגרת מגיע לכ־180 ליטר — מיכל תסיסה ביולוגי משוכלל שמפרק תאית שאדם כלל לא מסוגל לעכל.',
    '💡 הידעת? פרות יוצרות חברויות קבועות בסככה, מזהות עשרות חברות עדר, ורמת הסטרס שלהן יורדת משמעותית כשהן ליד "החברה הקבועה".',
    '💡 הידעת? כל דקה של רביצה נוחה בסככה מגבירה את זרימת הדם לעטין בכ־25% לעומת עמידה — מנוחה טובה שווה יותר חלב!',
    '💡 הידעת? חוש הריח של פרה מפותח עד כדי כך שהיא מסוגל להריח מקורות מזון או שינויים בסביבה ממרחק של עד 8 קילומטרים.',
    '💡 הידעת? בלסת של פרה אין שיניים קדמיות עליונות — יש לה כרית חניכיים קשיחה שבעזרתה והלשון היא אוספת את הבלילה.',
    '💡 הידעת? קולוסטרום איכותי בשעתיים הראשונות לחיי העגלה הוא "חיסון הזהב" שלה — העגל נולד ללא נוגדנים בדם כלל.',
    '💡 הידעת? פרה מבצעת בממוצע כ־40,000 תנועות לעיסה ביממה בין אכילת הבלילה להעלאת הגרה!',
    '💡 הידעת? הטמפרטורה האידיאלית לפרת חלב היא בין 5 ל־20 מעלות בלבד — כבר מ־22 מעלות בלחות גבוהה מתחיל עומס חום.',
    '💡 הידעת? כ־87% מהחלב הם מים וכ־13% מוצקים יקרי ערך (שומן, חלבון קזאין ומי גבינה, לקטוז ומינרלים).'
  ];

  function detectChatLangFromText(text, pref) {
    const p = String(pref || '').trim().toLowerCase();
    if (p === 'he' || p === 'en' || p === 'th' || p === 'ml') return p;
    const s = String(text || '');
    const mlCnt = (s.match(/[\u0D00-\u0D7F]/g) || []).length;
    const thaiCnt = (s.match(/[\u0E00-\u0E7F]/g) || []).length;
    const heCnt = (s.match(/[\u0590-\u05FF]/g) || []).length;
    const enCnt = (s.match(/[A-Za-z]/g) || []).length;
    if (mlCnt >= 2 && mlCnt >= heCnt && mlCnt >= thaiCnt) return 'ml';
    if (thaiCnt >= 2 && thaiCnt >= heCnt && thaiCnt >= mlCnt) return 'th';
    if (heCnt >= 1 && heCnt >= thaiCnt && heCnt >= mlCnt) return 'he';
    if (enCnt >= 3 && heCnt === 0 && thaiCnt === 0 && mlCnt === 0) return 'en';
    return 'he';
  }
  function dirForChatLang(lang) { return (lang === 'en' || lang === 'th' || lang === 'ml') ? 'ltr' : 'rtl'; }
  global.__bakaiDetectChatLang = detectChatLangFromText;
  global.__bakaiDirForChatLang = dirForChatLang;

  function buildWaitingQuipDeck(questionText, farmId, langPref) {
    const q = String(questionText || '').trim();
    const effLang = detectChatLangFromText(q, langPref);
    if (effLang === 'ml') {
      const toO = (t) => ({ text: t, cow_tag: null });
      return [
        toO('🤠 നല്ല ചോദ്യം — ഫാം ഡാറ്റ പരിശോധിക്കുന്നു...'),
        toO('💡 അറിയാമോ? 1 ലിറ്റർ പാൽ ഉത്പാദിപ്പിക്കാൻ ഏകദേശം 450 ലിറ്റർ രക്തം അകിടിലൂടെ ഒഴുകുന്നു!'),
        toO('🔍 NOA, Afimilk വിവരങ്ങൾ കൃത്യമായി ഒത്തുനോക്കുന്നു...'),
        toO('📊 ഓരോ പശുവിന്റെയും നമ്പറും തീയതിയും പരിശോധിക്കുന്നു...'),
        toO('🏁 ഉടൻ മറുപടി തയ്യാറാകും!')
      ];
    }
    if (effLang === 'en') {
      const toO = (t) => ({ text: t, cow_tag: null });
      return [
        toO('🤠 Great question — stepping into the data barn to check...'),
        toO('💡 Did you know? Producing 1 liter of milk sends ~450 liters of blood through the cow’s udder!'),
        toO('🔍 Cross-checking NOA, Afimilk, and herd records carefully...'),
        toO('💡 Did you know? A healthy cow ruminates 7–9 hours a day and produces ~150 L of saliva daily.'),
        toO('📊 Verifying every cow tag and date — zero guesswork here...'),
        toO('🏁 Final stretch — putting together a clean, verified answer!')
      ];
    }
    if (effLang === 'th') {
      const toO = (t) => ({ text: t, cow_tag: null });
      return [
        toO('🤠 คำถามดีมาก — กำลังเข้าไปตรวจสอบข้อมูลในฟาร์ม...'),
        toO('💡 รู้หรือไม่? การผลิตน้ำนม 1 ลิตร ต้องใช้เลือดไหลเวียนผ่านเต้านมประมาณ 450 ลิตร!'),
        toO('🔍 กำลังเทียบข้อมูลจาก NOA และ Afimilk อย่างละเอียด...'),
        toO('💡 รู้หรือไม่? โคนมที่สุขภาพดีจะเคี้ยวเอื้องประมาณ 7–9 ชั่วโมงต่อวัน'),
        toO('📊 กำลังตรวจสอบหมายเลขโคและวันที่ทีละตัว ไม่มีการเดา...'),
        toO('🏁 ใกล้เสร็จแล้ว — กำลังจัดทำคำตอบที่ชัดเจนให้คุณ!')
      ];
    }
    const toObj = (v) => (v && typeof v === 'object') ? v : { text: String(v || ''), cow_tag: null, has_video: false, video_url: null };
    const isShortAck = q.length <= 14 && !/[?？\d]/.test(q) && /^(תודה|מעולה|אחלה|יופי|הבנתי|בסדר|טוב|אוקיי|סבבה|תבורך)/.test(q);
    if (isShortAck) {
      return [toObj('😊 בשמחה — מסדר תשובה קצרה...')];
    }

    const pickFresh = (arr) => {
      const fresh = [];
      const stale = [];
      for (const raw of arr) {
        const item = toObj(raw);
        if (_recentlyShownQuips.includes(item.text)) stale.push(item);
        else fresh.push(item);
      }
      const shuffle = (a) => {
        const c = a.slice();
        for (let i = c.length - 1; i > 0; i--) {
          const j = Math.floor(Math.random() * (i + 1));
          const t = c[i]; c[i] = c[j]; c[j] = t;
        }
        return c;
      };
      return [...shuffle(fresh), ...shuffle(stale)];
    };

    const topicOpeners = [];
    if (/יונק|עגל|אלמושנינו|גמיל|קולוסטרום|בריקס|תמ"י|adg/i.test(q)) {
      topicOpeners.push(
        '🐮 עובר תא-תא ביונקייה ובודק תגי אוזן, תאריכי לידה ויציאות...',
        '🍼 מציץ ביומני היונקייה — מוודא שאף עגל לא התחבא מאחורי הדלי...',
        '📋 סופר ראשים ביונקייה ומצליב מול התעודות בנעה...'
      );
    }
    if (/פר\b|פרים|שידוך|גנטיק|שארות|זרמה|שיאון|הזרע|התעברות|המלט/.test(q)) {
      topicOpeners.push(
        '🧬 פותח את ספר היוחסין ובודק שארות שלא יהיו הפתעות במשפחה...',
        '🐂 עובר על קטלוג הפרים וההזרעות עם זכוכית מגדלת גנטית...',
        '📈 מחשב נתוני פוריות והתעברות בלי ליפול בכפילויות רישום...'
      );
    }
    if (/חלב|חמ"מ|חמ״מ|ecm|תנוב|שומן|חלבון|סמ"ק|תאים|ביקורת/.test(q)) {
      topicOpeners.push(
        '🥛 בודק כל ליטר מהמכון — אצלנו לא מעגלים פינות ולא ליטרים...',
        '🧪 מצליב תנובות, אחוזי שומן וחלבון כמו בביקורת חלב קפדנית...',
        '📊 שולף מדידות חליבה ומפריד בפינצטה בין חליבה בודדת ליממה מלאה...'
      );
    }
    if (/קטוזיס|חמצת|fpr|דלקת|עטין|רופא|וטרינר|טיפול|תרופ|המתנה/.test(q)) {
      topicOpeners.push(
        '🩺 שם סטטוסקופ וירטואלי ובודק מי מעלה גרה בנחת ומי מאותתת...',
        '💊 עובר על כרטיסי הטיפולים והמדדים הקליניים בלי לנחש אבחנות...',
        '🔬 מצליב מוליכות, יחס שומן-חלבון ודקות העלאת גרה מהימים האחרונים...'
      );
    }
    if (/צליע|טילוף|רגל|ניידות|cattleeye/i.test(q)) {
      topicOpeners.push(
        '🐾 בודק ציוני ניידות ותאריכי טילוף — צעד אחר צעד...',
        '🥾 מסתכל על מסלול היציאה מהמכון ומסנן פרות שרק נטלפו לאחרונה...'
      );
    }
    if (/דוח|טבל|אקסל|קבוע|תזמון|התרא|קישור|אפליקצ/.test(q)) {
      topicOpeners.push(
        '📊 מסדר את העמודות פלס כמו חליבת בוקר מתוקתקת...',
        '🛠️ מכין את התשתית לדוח נקי ומאומת שאפשר לסמוך עליו בעיניים עצומות...'
      );
    }

    const generalOpeners = [
      '🤠 שאלה טובה — שם מגפיים ונכנס לסככת הנתונים לבדוק...',
      '🔍 מפשיל שרוולים וחופר במסד הנתונים — לא שולפים פה תשובות מהמותן...',
      '🚜 מניע את הטרקטור של השאילתות ויוצא לסיבוב בדיקה ברפת...',
      '☕ מוזג קפה של חליבת בוקר ופותח את הטבלאות הרלוונטיות...',
      '🧠 שאלה מעניינת — מתכנן מסלול בדיקה קצר ומדויק מול המסד...'
    ];

    const midWorkQuips = [
      '🐄 עדיין חופר בנתונים — הפרות מעלות גרה ואני מעלה שאילתות...',
      '📚 מצליב רשומות מנעה ומאפימילק שלא תתחבא אף פרה בפינה...',
      '🧹 מסנן כפילויות ורעשי רקע — רפתן טוב מודד פעמיים לפני שהוא עונה...',
      '💡 שאלה עם בשר הבאת פה — מזקק רק נתונים מאומתים מהשטח...',
      '🚜 הופך עוד שתי טבלאות במסד כדי להביא תמונה מלאה ולא חצי סיפור...',
      '🌾 בורר את הגרעינים מהמוץ בתוך הבלילה של הנתונים...',
      '🔎 מאמת תאריכים ומספרי אוזן אחד-אחד — אפס המצאות ואפס עיגולי פינות...',
      '📡 מתשאל את היסטוריית האירועים של העדר בשידור ישיר...',
      '⚖️ שוקל כל נתון על המאזניים לפני שהוא נכנס לטבלה שלך...',
      '🗂️ פותח גם את הקלסרים המאובקים מאחורה כדי לא לפספס שום פרט...'
    ];

    const deepWorkQuips = [
      '🏋️ חתיכת מחקר הרמת פה — גם פרה שיאנית צריכה עוד דקה במכון...',
      '🎯 תופס את השורות האחרונות בלאסו ומאמת שאף מספר לא התבלבל...',
      '🧪 עובר שורה-שורה עם זכוכית מגדלת — בלי ניחושים ובלי חלב דליל...',
      '🛠️ מרכיב את התשובה הסופית ובודק שכל קישור ונתון עומדים בתקן בקאי...',
      '🏁 ישורת אחרונה במכון החליבה של הנתונים — לא נרדמתי בשמירה, כבר אצלך!'
    ];

    const fid = String(farmId || '').trim();
    const farmFacts = pickFresh(_dykFactsByFarm[fid] || []);
    const generalFacts = pickFresh(GENERAL_DAIRY_DYK);
    const orderedOpeners = topicOpeners.length
      ? [...pickFresh(topicOpeners), ...pickFresh(generalOpeners)]
      : pickFresh(generalOpeners);
    const mids = pickFresh(midWorkQuips);
    const deeps = pickFresh(deepWorkQuips);

    // Prioritize live farm facts (especially ones with CattleEye video!) interleaved with dairy science DYK
    const videoFirstFarm = [
      ...farmFacts.filter(x => x.has_video || x.video_url),
      ...farmFacts.filter(x => !x.has_video && !x.video_url),
    ];
    const dykPool = [];
    let fi = 0, gi = 0;
    while (fi < videoFirstFarm.length || gi < generalFacts.length) {
      if (fi < videoFirstFarm.length) dykPool.push(videoFirstFarm[fi++]);
      if (fi < videoFirstFarm.length) dykPool.push(videoFirstFarm[fi++]);
      if (gi < generalFacts.length) dykPool.push(generalFacts[gi++]);
    }
    const seenTxt = new Set();
    const uniqDyk = dykPool.filter(it => {
      if (!it || !it.text || seenTxt.has(it.text)) return false;
      seenTxt.add(it.text);
      return true;
    });

    const deck = [];
    if (orderedOpeners[0]) deck.push(orderedOpeners[0]);
    if (uniqDyk[0]) deck.push(uniqDyk[0]);
    if (mids[0]) deck.push(mids[0]);
    if (uniqDyk[1]) deck.push(uniqDyk[1]);
    if (mids[1]) deck.push(mids[1]);
    if (uniqDyk[2]) deck.push(uniqDyk[2]);
    if (deeps[0]) deck.push(deeps[0]);
    if (uniqDyk[3]) deck.push(uniqDyk[3]);
    if (deeps[1]) deck.push(deeps[1]);
    if (uniqDyk[4]) deck.push(uniqDyk[4]);
    if (deeps[2]) deck.push(deeps[2]);
    return deck;
  }
  global.__bakaiBuildWaitingQuipDeck = buildWaitingQuipDeck;
  global.__bakaiRememberShownQuip = rememberShownQuip;
  global.__bakaiQuipRotateMs = QUIP_ROTATE_MS;

  function injectCssOnce() {
    if (document.getElementById('bakaiChatKitCss')) return;
    const st = document.createElement('style');
    st.id = 'bakaiChatKitCss';
    st.textContent = `
      .bck-preview-bar {
        display: none; flex-wrap: wrap; gap: 8px; padding: 8px 14px;
        background: #F4F7FC; border-top: 1px solid #D6DFEA;
      }
      .bck-preview-bar.open { display: flex; }
      .bck-thumb {
        position: relative; width: 58px; height: 58px; border-radius: 10px;
        overflow: hidden; border: 1.5px solid #B6C7DE; background: #fff; flex-shrink: 0;
      }
      .bck-thumb img { width: 100%; height: 100%; object-fit: cover; display: block; cursor: pointer; }
      .bck-thumb-remove {
        position: absolute; top: 2px; left: 2px; width: 20px; height: 20px;
        border-radius: 50%; border: none; background: rgba(15, 23, 42, 0.78);
        color: #fff; font-size: 12px; font-weight: 800; line-height: 1;
        cursor: pointer; display: flex; align-items: center; justify-content: center; padding: 0;
      }
      .bck-attach-wrap { position: relative; flex-shrink: 0; }
      .bck-attach-btn {
        width: 40px; height: 40px; border-radius: 50%; flex-shrink: 0;
        border: 1.5px solid #B6C7DE; background: #fff; color: #1B365D;
        display: inline-flex; align-items: center; justify-content: center;
        cursor: pointer; padding: 0; position: relative;
      }
      .bck-attach-btn:hover { background: #E7EEF6; }
      .bck-attach-btn.has-files { border-color: #2563EB; background: #EFF6FF; color: #1D4ED8; }
      .bck-attach-badge {
        position: absolute; top: -4px; right: -4px; min-width: 17px; height: 17px;
        border-radius: 999px; background: #2563EB; color: #fff; font-size: 10px;
        font-weight: 800; display: flex; align-items: center; justify-content: center;
        padding: 0 4px;
      }
      .bck-attach-menu {
        position: absolute; bottom: 48px; left: 0; min-width: 215px; max-width: calc(100vw - 32px);
        background: #fff; border: 1px solid #CBD5E1; border-radius: 12px;
        box-shadow: 0 10px 28px rgba(15, 23, 42, 0.18); padding: 6px;
        display: none; flex-direction: column; gap: 4px; z-index: 40;
      }
      .bck-attach-menu.open { display: flex; }
      .bck-attach-item {
        display: flex; align-items: center; gap: 8px; width: 100%;
        background: transparent; border: none; border-radius: 8px;
        padding: 9px 10px; font-size: 13px; font-weight: 700; color: #1E293B;
        cursor: pointer; text-align: right; font-family: inherit;
      }
      .bck-attach-item:hover { background: #EFF4FA; color: #1B365D; }
      .bck-msg-imgs {
        display: flex; flex-wrap: wrap; gap: 6px; margin-bottom: 6px;
      }
      .bck-msg-imgs img {
        max-width: 170px; max-height: 150px; border-radius: 8px;
        border: 1px solid #CBD5E1; cursor: zoom-in; object-fit: cover;
      }
      .bck-user-actions {
        display: flex; gap: 6px; margin-top: 6px; justify-content: flex-end;
        opacity: 0.85;
      }
      .bck-user-actions .msg-action-btn {
        font-size: 11px; padding: 2px 7px; background: rgba(255,255,255,0.75);
      }
      .bck-load-older-wrap {
        display: flex; justify-content: center; padding: 4px 0 8px;
      }
      .bck-load-older-btn {
        background: #F1F5F9; color: #1B365D; border: 1px solid #CBD5E1;
        border-radius: 999px; padding: 5px 14px; font-size: 12px; font-weight: 700;
        cursor: pointer; font-family: inherit;
      }
      .bck-load-older-btn:hover { background: #E2E8F0; }
      .bck-lightbox {
        position: fixed; inset: 0; z-index: 220; background: rgba(15, 23, 42, 0.88);
        display: none; align-items: center; justify-content: center; padding: 16px;
      }
      .bck-lightbox.open { display: flex; }
      .bck-lightbox img {
        max-width: 96vw; max-height: 90vh; border-radius: 10px;
        box-shadow: 0 12px 36px rgba(0, 0, 0, 0.45);
      }
      .bck-lightbox-close {
        position: fixed; top: 14px; left: 16px; background: rgba(255,255,255,0.92);
        color: #0F172A; border: none; border-radius: 999px; padding: 6px 14px;
        font-size: 14px; font-weight: 800; cursor: pointer;
      }
      .bck-toast {
        position: fixed; bottom: 82px; left: 50%; transform: translateX(-50%);
        z-index: 210; background: #1B365D; color: #fff; border-radius: 999px;
        padding: 8px 16px; font-size: 13px; font-weight: 700;
        box-shadow: 0 8px 24px rgba(15, 23, 42, 0.25);
        display: none; max-width: 92vw; text-align: center;
        align-items: center; gap: 10px;
      }
      .bck-toast.open { display: inline-flex; }
      .bck-toast-undo {
        background: #fff; color: #1B365D; border: none; border-radius: 999px;
        padding: 3px 11px; font-size: 12px; font-weight: 800; cursor: pointer;
        font-family: inherit;
      }
      .bck-toast-undo:hover { background: #E7EEF6; }
      /* Warm Claude x BakAI Portal aesthetic (preserving Heebo font) */
      #aiDrawer[data-standalone="1"] { position: relative; }
      #aiDrawer { overflow: hidden; max-width: 100vw; background: #FAF9F7 !important; touch-action: manipulation; }
      #aiDrawer .drawer-body { background: #FAF9F7; }
      #aiDrawer .chat-messages { gap: 14px; }
      #aiDrawer .msg {
        border-radius: 16px; line-height: 1.7; font-size: 14.5px;
      }
      #aiDrawer .msg.user {
        background: #EDF3FA; color: #162E50;
        border: 1px solid #C9D8EB; border-radius: 16px 4px 16px 16px;
        padding: 11px 15px; box-shadow: none;
      }
      #aiDrawer .msg.bot {
        background: #FFFFFF; color: #1E242E;
        border: 1px solid #E8ECEF; border-radius: 16px 16px 4px 16px;
        padding: 14px 18px;
        box-shadow: 0 1px 4px rgba(15, 23, 42, 0.035);
      }
      #aiDrawer .msg.bot p { margin: 0 0 8px; }
      #aiDrawer .msg.bot p:last-of-type { margin-bottom: 0; }
      #aiDrawer .msg.bot ul, #aiDrawer .msg.bot ol { margin: 6px 0 8px; padding-inline-start: 20px; }
      #aiDrawer .msg.bot li { margin-bottom: 3px; }
      #aiDrawer .msg.bot table {
        width: 100%; border-collapse: collapse; margin: 10px 0; font-size: 13px;
        border-radius: 10px; overflow: hidden; display: block; overflow-x: auto;
      }
      #aiDrawer .msg.bot th, #aiDrawer .msg.bot td {
        border: none !important; border-bottom: 1px solid #E8EDF3 !important;
        padding: 8px 11px !important; text-align: start; white-space: nowrap;
      }
      #aiDrawer .msg.bot th {
        background: #F3F6FA; color: #1B365D; font-weight: 700;
        border-bottom: 2px solid #D5DFEB !important;
      }
      #aiDrawer .msg.bot tr:hover td { background: #F9FBFD; }
      #aiDrawer .msg.bot tbody tr:last-child td { border-bottom: none !important; }
      #aiDrawer .chat-toolbar {
        background: #F7F6F3; border-bottom: 1px solid #E4E1DA;
        padding: 8px 14px; display: flex; align-items: center; gap: 7px; flex-wrap: nowrap;
      }
      #aiDrawer .chat-input-bar {
        background: #F7F6F3; border-top: 1px solid #E4E1DA;
        padding: 10px 14px; padding-bottom: calc(10px + env(safe-area-inset-bottom, 0px));
        display: flex; align-items: flex-end; gap: 8px;
      }
      #aiDrawer .chat-input-bar textarea, #aiDrawer .chat-input-bar input {
        border: 1px solid #D2D8E0 !important; border-radius: 20px !important;
        background: #FFFFFF; padding: 10px 14px !important;
        transition: border-color 0.14s, box-shadow 0.14s;
      }
      #aiDrawer .chat-input-bar textarea:focus, #aiDrawer .chat-input-bar input:focus {
        outline: none; border-color: #1B365D !important;
        box-shadow: 0 0 0 3px rgba(27, 54, 93, 0.12);
      }
      #aiDrawer #aiSendBtn {
        border-radius: 999px; min-height: 40px; min-width: 58px;
        display: inline-flex; align-items: center; justify-content: center;
      }
      #aiDrawer #aiSendBtn.bck-stop-mode {
        background: #DC2626 !important; border-color: #DC2626 !important; color: #fff !important;
        min-width: 42px; padding: 0 12px; font-size: 16px;
        box-shadow: 0 2px 8px rgba(220, 38, 38, 0.28);
      }
      #aiDrawer #aiSendBtn.bck-stop-mode:hover { background: #B91C1C !important; }
      /* Sessions drawer button + slide-over panel */
      .bck-sess-toggle-btn {
        display: inline-flex; align-items: center; gap: 6px;
        max-width: 240px; min-width: 0;
        background: #fff; color: #1B365D; border: 1px solid #D2D8E0;
        border-radius: 9px; padding: 6px 10px; font-size: 12.5px; font-weight: 700;
        cursor: pointer; font-family: inherit; white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
      }
      .bck-sess-toggle-btn:hover { background: #EFF4FA; border-color: #B6C7DE; }
      .bck-sess-toggle-label { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; max-width: 170px; }
      .bck-sessions-backdrop {
        position: absolute; inset: 0; z-index: 60; background: rgba(15, 23, 42, 0.34);
        display: none;
      }
      .bck-sessions-backdrop.open { display: block; }
      .bck-sessions-panel {
        position: absolute; top: 0; bottom: 0; right: 0; z-index: 65;
        width: min(300px, 84%); background: #FAF9F7; border-left: 1px solid #DDD8CE;
        box-shadow: -8px 0 28px rgba(15, 23, 42, 0.14);
        display: flex; flex-direction: column;
        transform: translateX(102%); visibility: hidden; pointer-events: none;
        transition: transform 0.2s ease, visibility 0.2s ease;
      }
      html[dir="ltr"] .bck-sessions-panel {
        right: auto; left: 0; border-left: none; border-right: 1px solid #DDD8CE;
        box-shadow: 8px 0 28px rgba(15, 23, 42, 0.14);
        transform: translateX(-102%);
      }
      .bck-sessions-panel.open, html[dir="ltr"] .bck-sessions-panel.open {
        transform: translateX(0); visibility: visible; pointer-events: auto;
      }
      .bck-sess-panel-hdr {
        padding: 12px 14px 8px; display: flex; align-items: center; justify-content: space-between;
        border-bottom: 1px solid #ECE8E0;
      }
      .bck-sess-panel-title { font-size: 14px; font-weight: 800; color: #1B365D; }
      .bck-sess-close-btn {
        background: transparent; border: none; color: #5A6B82; font-size: 17px;
        font-weight: 800; cursor: pointer; padding: 2px 6px; border-radius: 6px;
      }
      .bck-sess-close-btn:hover { background: #EAE6DF; color: #1B365D; }
      .bck-sess-new-btn {
        margin: 10px 12px 6px; padding: 9px 12px; border-radius: 10px;
        background: #1B365D; color: #fff; border: none; font-size: 13.5px; font-weight: 800;
        cursor: pointer; font-family: inherit; display: flex; align-items: center; justify-content: center; gap: 6px;
      }
      .bck-sess-new-btn:hover { background: #102442; }
      .bck-sess-sep { border: none; border-top: 1px solid #E2DDD3; margin: 6px 12px 4px; }
      .bck-sess-list-lbl {
        padding: 4px 14px 2px; font-size: 11px; font-weight: 800; color: #6B7280;
      }
      .bck-sess-list {
        flex: 1; overflow-y: auto; padding: 4px 8px 14px; display: flex; flex-direction: column; gap: 3px;
      }
      .bck-sess-item {
        width: 100%; text-align: right; background: transparent; border: 1px solid transparent;
        border-radius: 10px; padding: 9px 10px; cursor: pointer; font-family: inherit;
        display: flex; flex-direction: column; gap: 2px; color: #1E293B;
      }
      .bck-sess-item:hover { background: #EFECE6; }
      .bck-sess-item.active { background: #E7EEF6; border-color: #B6C7DE; color: #1B365D; }
      .bck-sess-item-title {
        font-size: 13px; font-weight: 700; white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
      }
      .bck-sess-item-meta { font-size: 11px; color: #64748B; font-variant-numeric: tabular-nums; }
      .bck-sess-empty { padding: 18px 12px; font-size: 12.5px; color: #6B7280; text-align: center; }
      /* Styled delete modal */
      .bck-modal-backdrop {
        position: fixed; inset: 0; z-index: 240; background: rgba(15, 23, 42, 0.45);
        display: none; align-items: center; justify-content: center; padding: 18px;
      }
      .bck-modal-backdrop.open { display: flex; }
      .bck-modal-card {
        width: min(380px, 100%); background: #fff; border-radius: 16px;
        border: 1px solid #E2E8F0; box-shadow: 0 20px 50px rgba(15, 23, 42, 0.25);
        padding: 20px; display: flex; flex-direction: column; gap: 12px; text-align: right;
      }
      .bck-modal-title { margin: 0; font-size: 16.5px; font-weight: 800; color: #0F172A; }
      .bck-modal-desc { margin: 0; font-size: 13.5px; color: #475569; line-height: 1.5; overflow-wrap: anywhere; }
      .bck-modal-btns { display: flex; justify-content: flex-end; gap: 8px; margin-top: 4px; }
      .bck-modal-cancel {
        background: #F1F5F9; color: #334155; border: 1px solid #CBD5E1;
        border-radius: 9px; padding: 8px 14px; font-size: 13px; font-weight: 700;
        cursor: pointer; font-family: inherit;
      }
      .bck-modal-danger {
        background: #DC2626; color: #fff; border: none;
        border-radius: 9px; padding: 8px 16px; font-size: 13px; font-weight: 800;
        cursor: pointer; font-family: inherit;
      }
      .bck-modal-danger:hover { background: #B91C1C; }
      /* Compact 4-icon bot actions bar & popovers */
      .msg-actions.bck-actions-compact {
        display: flex; align-items: center; gap: 4px; margin-top: 10px;
        padding-top: 7px; border-top: 1px solid #EEF1F5; position: relative;
      }
      .bck-icon-act {
        width: 32px; height: 32px; border-radius: 8px; border: 1px solid transparent;
        background: transparent; color: #5A6B82; display: inline-flex;
        align-items: center; justify-content: center; cursor: pointer;
        padding: 0; font-size: 15px; transition: background 0.14s, color 0.14s, border-color 0.14s;
      }
      .bck-icon-act:hover { background: #EFF4FA; color: #1B365D; border-color: #D6DFEA; }
      .bck-icon-act.active { background: #E7EEF6; color: #1B365D; border-color: #B6C7DE; }
      .bck-act-menu-wrap { position: relative; display: inline-flex; }
      .bck-act-popover {
        position: absolute; bottom: 38px; right: 0; min-width: 175px;
        background: #fff; border: 1px solid #D6DFEA; border-radius: 12px;
        box-shadow: 0 12px 30px rgba(15, 23, 42, 0.16); padding: 5px;
        display: none; flex-direction: column; gap: 2px; z-index: 50;
      }
      .msg.bot[dir="ltr"] .bck-act-popover { right: auto; left: 0; }
      .bck-act-popover.open { display: flex; }
      .bck-act-menu-item {
        display: flex; align-items: center; gap: 8px; width: 100%;
        background: transparent; border: none; border-radius: 8px;
        padding: 8px 10px; font-size: 13px; font-weight: 600; color: #1E293B;
        cursor: pointer; text-align: right; font-family: inherit; white-space: nowrap;
      }
      .bck-act-menu-item:hover { background: #EFF4FA; color: #1B365D; }
      /* Continue context banner in draft new session */
      .bck-continue-banner {
        display: flex; align-items: flex-start; justify-content: space-between; gap: 8px;
        background: #EFF6FF; border: 1px solid #BFDBFE; border-radius: 12px;
        padding: 10px 13px; font-size: 12.5px; color: #1E3A8A; line-height: 1.45;
      }
      .bck-continue-dismiss {
        background: transparent; border: none; color: #1E3A8A; font-weight: 800;
        cursor: pointer; font-size: 14px; padding: 0 4px; flex-shrink: 0;
      }
      .bck-stop-note {
        margin-top: 6px; font-size: 12px; font-weight: 700; color: #64748B;
      }
      #aiDrawer.bck-resizable {
        min-width: 320px; max-width: 96vw;
      }
      .bck-resize-edge {
        position: absolute; top: 0; right: -4px; width: 10px; height: 100%;
        cursor: ew-resize; z-index: 24; touch-action: none;
        display: flex; align-items: center; justify-content: center;
      }
      .bck-resize-edge::after {
        content: ''; width: 3px; height: 42px; border-radius: 99px;
        background: rgba(27, 54, 93, 0.22); transition: background 0.15s;
      }
      .bck-resize-edge:hover::after { background: rgba(27, 54, 93, 0.58); }
      .bck-resize-edge-l {
        right: auto; left: -4px; display: none;
      }
      .bck-resize-edge-b {
        position: absolute; left: 16px; right: 16px; bottom: -4px; height: 10px;
        cursor: ns-resize; z-index: 24; touch-action: none; display: none;
        align-items: center; justify-content: center;
      }
      .bck-resize-edge-b::after {
        content: ''; width: 46px; height: 3px; border-radius: 99px;
        background: rgba(27, 54, 93, 0.22); transition: background 0.15s;
      }
      .bck-resize-edge-b:hover::after { background: rgba(27, 54, 93, 0.58); }
      .bck-resize-corner {
        position: absolute; right: 2px; bottom: 2px; width: 22px; height: 22px;
        cursor: nwse-resize; z-index: 26; touch-action: none; display: none;
        background: linear-gradient(135deg, transparent 42%, rgba(27, 54, 93, 0.45) 42%, rgba(27, 54, 93, 0.45) 56%, transparent 56%, transparent 70%, rgba(27, 54, 93, 0.65) 70%);
        border-radius: 0 0 12px 0; transition: transform 0.12s, opacity 0.12s;
      }
      .bck-resize-corner-bl {
        right: auto; left: 2px; bottom: 2px; cursor: nesw-resize;
        background: linear-gradient(225deg, transparent 42%, rgba(27, 54, 93, 0.45) 42%, rgba(27, 54, 93, 0.45) 56%, transparent 56%, transparent 70%, rgba(27, 54, 93, 0.65) 70%);
        border-radius: 0 0 0 12px;
      }
      .bck-resize-corner:hover { transform: scale(1.12); }
      #aiDrawer.bck-floating {
        border: 1px solid #B6C7DE; border-radius: 16px;
        box-shadow: 0 22px 60px rgba(15, 23, 42, 0.28);
        min-width: 320px; min-height: 360px; max-width: 96vw; max-height: 94vh;
        overflow: hidden; transition: none;
      }
      #aiDrawer.bck-floating.open { transform: none !important; }
      #aiDrawer.bck-floating .bck-resize-corner,
      #aiDrawer.bck-floating .bck-resize-edge-l,
      #aiDrawer.bck-floating .bck-resize-edge-b { display: flex; }
      #aiDrawer.bck-floating .drawer-header { cursor: move; user-select: none; }
      .bck-del-sess-btn {
        background: #FEF2F2; color: #B91C1C; border: 1px solid #FECACA;
        border-radius: 8px; padding: 5px 9px; font-size: 13px; font-weight: 700;
        cursor: pointer; font-family: inherit; flex: 0 0 auto;
        margin-inline-start: auto;
        transition: background 0.14s, opacity 0.14s, transform 0.1s;
      }
      .bck-del-sess-btn:hover:not(:disabled) { background: #FEE2E2; }
      .bck-del-sess-btn:active:not(:disabled) { transform: scale(0.95); }
      .bck-del-sess-btn:disabled { opacity: 0.42; cursor: not-allowed; }
      .bck-win-btn {
        background: #fff; color: #1B365D; border: 1px solid #B6C7DE;
        border-radius: 8px; padding: 5px 9px; font-size: 12px; font-weight: 700;
        cursor: pointer; font-family: inherit; display: inline-flex; align-items: center; gap: 4px;
      }
      .bck-win-btn:hover { background: #E7EEF6; }
      .bck-retry-wrap { margin-top: 10px; display: flex; gap: 8px; flex-wrap: wrap; }
      .bck-retry-btn {
        background: #1B365D; color: #fff; border: none; border-radius: 8px;
        padding: 7px 14px; font-size: 13px; font-weight: 700; cursor: pointer; font-family: inherit;
      }
      .bck-retry-btn:hover { background: #102442; }
      .bck-suggest-wrap {
        margin-top: 10px; padding-top: 8px; border-top: 1px dashed #CBD5E1;
        display: flex; flex-wrap: wrap; gap: 6px; align-items: center;
      }
      .bck-suggest-lbl {
        font-size: 11px; font-weight: 800; color: #475569; width: 100%; margin-bottom: 1px;
      }
      .bck-suggest-chip {
        background: #EFF6FF; color: #1E3A8A; border: 1.5px solid #93C5FD;
        border-radius: 999px; padding: 5px 12px; font-size: 12.5px; font-weight: 800;
        cursor: pointer; font-family: inherit; text-align: right; line-height: 1.3;
        transition: transform 0.1s ease, background-color 0.14s ease, box-shadow 0.14s ease;
      }
      .bck-suggest-chip:hover { background: #DBEAFE; border-color: #3B82F6; box-shadow: 0 2px 6px rgba(37,99,235,0.14); }
      .bck-suggest-chip:active { transform: scale(0.96); }
      .bck-work-card {
        display: flex; flex-direction: column; gap: 6px; padding: 2px 0;
      }
      .bck-work-top {
        display: flex; align-items: center; gap: 7px; flex-wrap: wrap;
        font-size: 13.5px; font-weight: 800; color: #1B365D;
      }
      .bck-work-dot {
        width: 9px; height: 9px; border-radius: 50%; background: #2563EB; flex-shrink: 0;
        box-shadow: 0 0 0 0 rgba(37,99,235,0.55);
        animation: bckWorkPulse 1.35s infinite ease-out;
      }
      @keyframes bckWorkPulse {
        0% { transform: scale(0.92); box-shadow: 0 0 0 0 rgba(37,99,235,0.55); }
        70% { transform: scale(1.08); box-shadow: 0 0 0 7px rgba(37,99,235,0); }
        100% { transform: scale(0.92); box-shadow: 0 0 0 0 rgba(37,99,235,0); }
      }
      .bck-work-meta {
        font-size: 11.5px; font-weight: 700; color: #64748B;
        background: #EFF4FA; border-radius: 999px; padding: 1px 8px;
        font-variant-numeric: tabular-nums;
      }
      .bck-work-bar {
        height: 3px; width: 100%; border-radius: 999px; background: #E2E8F0;
        overflow: hidden; position: relative;
      }
      .bck-work-bar::after {
        content: ''; position: absolute; top: 0; bottom: 0; width: 38%;
        border-radius: 999px;
        background: linear-gradient(90deg, transparent, #2563EB, #0EA5E9, transparent);
        animation: bckWorkSlide 1.45s infinite ease-in-out;
      }
      @keyframes bckWorkSlide {
        0% { right: -40%; }
        100% { right: 102%; }
      }
      .bck-work-quip {
        font-size: 12.8px; color: #334155; font-weight: 600;
        background: #F8FAFC; border-right: 3px solid #60A5FA;
        padding: 6px 10px; border-radius: 7px; line-height: 1.48;
        animation: bckQuipFade 0.34s ease-out;
      }
      .bck-work-quip.is-dyk {
        background: #FFFBEB; border-right-color: #F59E0B; color: #78350F; font-weight: 700;
      }
      .bck-dyk-vid-wrap {
        margin-top: 7px; border-radius: 10px; overflow: hidden;
        border: 1.5px solid #FCD34D; background: #0F172A; max-width: 290px;
        box-shadow: 0 3px 10px rgba(15,23,42,0.14);
      }
      .bck-dyk-vid-wrap video {
        display: block; width: 100%; max-height: 168px; object-fit: cover; background: #0F172A;
      }
      .bck-dyk-vid-cap {
        font-size: 11px; font-weight: 800; color: #FEF3C7; background: rgba(15,23,42,0.88);
        padding: 3px 8px; display: flex; align-items: center; justify-content: space-between;
      }
      .bck-inline-vid-card {
        margin: 8px 0; border-radius: 12px; overflow: hidden;
        border: 1.5px solid #93C5FD; background: #0F172A; max-width: 380px;
        box-shadow: 0 4px 14px rgba(15,23,42,0.16);
      }
      .bck-inline-vid-card video {
        display: block; width: 100%; max-height: 240px; background: #0F172A;
      }
      .bck-inline-vid-bar {
        display: flex; align-items: center; justify-content: space-between; gap: 8px;
        padding: 5px 10px; background: #1E293B; color: #F8FAFC; font-size: 12px; font-weight: 800;
      }
      .bck-inline-vid-bar a {
        color: #93C5FD; text-decoration: none; font-size: 11.5px; font-weight: 800;
      }
      .bck-inline-vid-bar a:hover { text-decoration: underline; }
      .bck-lazy-vid-btn {
        display: inline-flex; align-items: center; gap: 8px; width: 100%;
        justify-content: space-between; padding: 10px 13px; border: none;
        background: linear-gradient(135deg, #1E293B 0%, #0F172A 100%);
        color: #F8FAFC; font-size: 13px; font-weight: 800; cursor: pointer;
        font-family: inherit; text-align: right;
      }
      .bck-lazy-vid-btn:hover { background: linear-gradient(135deg, #27374F 0%, #172554 100%); }
      .bck-lazy-vid-pill {
        background: #2563EB; color: #fff; border-radius: 999px;
        padding: 3px 10px; font-size: 11.5px; font-weight: 800; flex-shrink: 0;
      }
      @keyframes bckQuipFade {
        from { opacity: 0.25; transform: translateY(2px); }
        to { opacity: 1; transform: translateY(0); }
      }
      .msg-num-badge { display: inline-flex !important; align-items: center; gap: 6px; flex-wrap: wrap; }
      .msg-num-badge .msg-ts {
        font-weight: 600; color: #64748B; font-size: 10.5px;
        padding-left: 6px; border-left: 1px solid #CBD5E1;
        font-variant-numeric: tabular-nums;
      }
      .bck-farm-bar {
        display: flex; align-items: center; justify-content: space-between; gap: 10px;
        padding: 9px 14px; border-bottom: 2px solid #93C5FD;
        background: linear-gradient(135deg, #DBEAFE 0%, #EFF6FF 100%);
        color: #1E3A8A; flex-shrink: 0; flex-wrap: wrap;
      }
      .bck-farm-left { display: flex; align-items: center; gap: 10px; min-width: 0; }
      .bck-farm-avatar {
        width: 44px; height: 44px; border-radius: 12px; flex-shrink: 0;
        overflow: hidden; background: #fff; border: 2px solid currentColor;
        display: flex; align-items: center; justify-content: center;
        box-shadow: 0 2px 8px rgba(15, 23, 42, 0.12);
      }
      .bck-farm-avatar img { width: 100%; height: 100%; object-fit: cover; display: block; cursor: zoom-in; }
      .bck-farm-avatar-fallback { font-size: 20px; font-weight: 900; line-height: 1; }
      .bck-farm-meta { min-width: 0; }
      .bck-farm-title-row { display: flex; align-items: center; gap: 7px; flex-wrap: wrap; }
      .bck-farm-name { font-size: 15.5px; font-weight: 900; letter-spacing: -0.01em; }
      .bck-farm-code-pill {
        font-size: 11px; font-weight: 800; color: #fff; background: #1D4ED8;
        padding: 2px 8px; border-radius: 999px; font-variant-numeric: tabular-nums;
      }
      .bck-farm-sub { font-size: 11.5px; opacity: 0.85; font-weight: 600; margin-top: 1px; }
      .bck-farm-actions { display: flex; align-items: center; gap: 5px; flex-shrink: 0; }
      .bck-farm-logo-cta {
        display: inline-flex; align-items: center; gap: 5px;
        background: #fff; border: 1.5px dashed currentColor; border-radius: 10px;
        padding: 6px 10px; font-size: 12px; font-weight: 800; color: inherit;
        cursor: pointer; font-family: inherit; box-shadow: 0 2px 6px rgba(15,23,42,0.06);
      }
      .bck-farm-logo-cta:hover { filter: brightness(0.97); }
      .bck-farm-logo-edit {
        display: inline-flex; align-items: center; gap: 4px;
        background: rgba(255,255,255,0.86); border: 1px solid rgba(15,23,42,0.18);
        border-radius: 8px; padding: 4px 8px; font-size: 11.5px; font-weight: 700;
        color: #1E293B; cursor: pointer; font-family: inherit;
      }
      .bck-farm-logo-edit:hover { background: #fff; }
      .bck-file-thumb {
        position: relative; display: inline-flex; align-items: center; gap: 6px;
        max-width: 210px; padding: 6px 26px 6px 10px; border-radius: 10px;
        border: 1.5px solid #93C5FD; background: #fff; color: #1E3A8A;
        font-size: 12px; font-weight: 800; flex-shrink: 0;
      }
      .bck-file-thumb span { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
      .bck-msg-files { display: flex; flex-wrap: wrap; gap: 6px; margin-bottom: 6px; }
      .bck-msg-file {
        display: inline-flex; align-items: center; gap: 5px;
        padding: 4px 10px; border-radius: 8px; background: rgba(255,255,255,0.88);
        border: 1px solid #93C5FD; color: #1E3A8A; font-size: 12px; font-weight: 800;
      }
      #aiDrawer a.chat-report-link, #aiDrawer button.tag-link, #aiDrawer .msg-action-btn,
      #aiDrawer .starter-chip, #aiDrawer .bck-win-btn, #aiDrawer .bck-attach-btn,
      #aiDrawer .bck-retry-btn, #aiDrawer .btn {
        transition: transform 0.1s ease, background-color 0.14s ease, box-shadow 0.14s ease, opacity 0.14s ease;
        cursor: pointer;
      }
      #aiDrawer a.chat-report-link:hover, #aiDrawer button.tag-link:hover {
        filter: brightness(0.95);
        box-shadow: 0 2px 6px rgba(27, 54, 93, 0.16);
      }
      #aiDrawer a.chat-report-link:active, #aiDrawer button.tag-link:active,
      #aiDrawer .msg-action-btn:active, #aiDrawer .starter-chip:active,
      #aiDrawer .bck-win-btn:active, #aiDrawer .bck-attach-btn:active, #aiDrawer .btn:active {
        transform: scale(0.95);
      }
      .bck-clicked-pulse {
        background: #DBEAFE !important;
        border-color: #2563EB !important;
        color: #1E40AF !important;
        box-shadow: 0 0 0 3px rgba(37, 99, 235, 0.25) !important;
      }
      #aiDrawer[data-standalone="1"] .bck-farm-bar { padding: 5px 14px; }
      #aiDrawer[data-standalone="1"] .bck-farm-avatar { width: 32px; height: 32px; border-radius: 9px; }
      #aiDrawer[data-standalone="1"] .bck-farm-sub { display: none; }
      #aiDrawer.bck-has-history .starter-chips { display: none !important; }
      .bck-tools-toggle-btn {
        background: #fff; color: #1B365D; border: 1px solid #CBD5E1;
        border-radius: 8px; padding: 5px 8px; font-size: 13px; font-weight: 700;
        cursor: pointer; font-family: inherit; flex: 0 0 auto; line-height: 1.1;
      }
      .bck-tools-toggle-btn.active { background: #1B365D; color: #fff; border-color: #1B365D; }
      @media (min-width: 761px) {
        .bck-tools-toggle-btn { display: none !important; }
      }
      @media (max-width: 760px) {
        #bckFarmIdentityBar,
        #bckFloatToggleBtn,
        #bckPopoutWinBtn { display: none !important; }
        #aiDrawer .drawer-header { padding: 6px 10px !important; gap: 6px !important; }
        #aiDrawer .drawer-header h2 { font-size: 14px !important; }
        #aiDrawer #chatMemoryInfo { display: none !important; }
        #aiDrawer .chat-toolbar {
          padding: 5px 8px !important; gap: 5px !important;
          flex-wrap: nowrap !important; align-items: center !important; max-width: 100% !important; overflow: hidden !important;
        }
        #aiDrawer .bck-sess-toggle-btn {
          flex: 1 1 0 !important; min-width: 0 !important; max-width: none !important;
          padding: 5px 7px !important; font-size: 12px !important;
        }
        #aiDrawer .bck-sess-toggle-label { max-width: none !important; }
        #aiDrawer .chat-toolbar select#chatSessionSelect {
          flex: 1 1 auto !important; min-width: 0 !important; width: 0 !important;
          padding: 5px 7px !important; font-size: 12px !important;
        }
        #aiDrawer .chat-toolbar .btn { padding: 5px 8px !important; font-size: 12px !important; white-space: nowrap !important; flex-shrink: 0 !important; }
        #aiDrawer .bck-del-sess-btn { padding: 5px 8px !important; font-size: 12px !important; flex-shrink: 0 !important; }
        #aiDrawer:not(.bck-tools-open) #bckProviderSelect { display: none !important; }
        #aiDrawer.bck-tools-open .chat-toolbar { flex-wrap: wrap !important; }
        #aiDrawer.bck-tools-open #bckProviderSelect {
          flex: 1 1 100% !important; max-width: 100% !important;
          margin-top: 2px; font-size: 12px !important; padding: 5px 8px !important;
        }
        #aiDrawer .starter-chips {
          padding: 5px 10px !important; gap: 6px !important;
          flex-wrap: nowrap !important; overflow-x: auto !important; -webkit-overflow-scrolling: touch;
        }
        #aiDrawer .starter-chip {
          flex: 0 0 auto !important; white-space: nowrap !important;
          padding: 4px 9px !important; font-size: 11.5px !important;
        }
        #aiDrawer .drawer-body { padding: 8px 10px !important; gap: 8px !important; }
        #aiDrawer .chat-messages { gap: 8px !important; }
        #aiDrawer .msg { max-width: 96% !important; padding: 9px 11px !important; font-size: 14px !important; }
        #aiDrawer .chat-input-bar {
          padding: 6px 8px !important;
          padding-bottom: calc(6px + env(safe-area-inset-bottom, 0px)) !important;
          gap: 5px !important;
        }
        #aiDrawer .chat-input-bar textarea { min-height: 38px !important; padding: 7px 10px !important; font-size: 16px !important; }
        #aiDrawer .chat-input-bar input, #aiDrawer .chat-toolbar select { font-size: 16px !important; }
        #aiDrawer .bck-attach-btn { width: 36px !important; height: 36px !important; }
        #aiDrawer #aiSendBtn { padding: 7px 11px !important; font-size: 13px !important; }
        /* Keyboard-aware sizing: drawer follows the visible viewport so the input bar never hides behind the on-screen keyboard */
        #aiDrawer:not([data-standalone="1"]) {
          position: fixed !important;
          left: 0 !important;
          right: 0 !important;
          width: 100% !important;
          max-width: 100% !important;
          height: var(--bck-vvh, 100dvh) !important;
          max-height: var(--bck-vvh, 100dvh) !important;
          top: var(--bck-vvt, 0px) !important;
        }
        #aiDrawer .chat-input-bar { flex-shrink: 0 !important; }
      }
    `;
    document.head.appendChild(st);
  }

  function formatMsgDateTime(ts) {
    if (!ts) return '';
    const d = new Date(ts);
    if (isNaN(d.getTime())) return '';
    try {
      const parts = new Intl.DateTimeFormat('en-GB', {
        timeZone: 'Asia/Jerusalem',
        day: '2-digit',
        month: '2-digit',
        year: 'numeric',
        hour: '2-digit',
        minute: '2-digit',
        hour12: false,
      }).formatToParts(d);
      const map = {};
      parts.forEach((p) => { if (p.type !== 'literal') map[p.type] = p.value; });
      if (map.day && map.month && map.year && map.hour && map.minute) {
        return `${map.day}/${map.month}/${map.year} ${map.hour}:${map.minute}`;
      }
    } catch (_) {}
    const pad = (n) => String(n).padStart(2, '0');
    return `${pad(d.getDate())}/${pad(d.getMonth() + 1)}/${d.getFullYear()} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
  }

  function isTouchMobile() {
    try {
      if (global.matchMedia && global.matchMedia('(pointer: coarse)').matches) return true;
    } catch (_) {}
    return /Android|iPhone|iPad|iPod|Mobile/i.test(navigator.userAgent || '');
  }

  function showToast(msg, ms, optsToast) {
    injectCssOnce();
    let el = document.getElementById('bckToast');
    if (!el) {
      el = document.createElement('div');
      el.id = 'bckToast';
      el.className = 'bck-toast';
      document.body.appendChild(el);
    }
    el.innerHTML = '';
    const txtSpan = document.createElement('span');
    txtSpan.textContent = msg;
    el.appendChild(txtSpan);
    if (optsToast && optsToast.undoLabel && typeof optsToast.onUndo === 'function') {
      const uBtn = document.createElement('button');
      uBtn.type = 'button';
      uBtn.className = 'bck-toast-undo';
      uBtn.textContent = optsToast.undoLabel;
      uBtn.addEventListener('click', () => {
        el.classList.remove('open');
        clearTimeout(el._t);
        optsToast.onUndo();
      });
      el.appendChild(uBtn);
    }
    el.classList.add('open');
    clearTimeout(el._t);
    el._t = setTimeout(() => el.classList.remove('open'), ms || 2400);
  }

  function openLightbox(src) {
    injectCssOnce();
    let lb = document.getElementById('bckLightbox');
    if (!lb) {
      lb = document.createElement('div');
      lb.id = 'bckLightbox';
      lb.className = 'bck-lightbox';
      lb.innerHTML = '<button type="button" class="bck-lightbox-close">✕ סגור</button><img alt="תמונה מוגדלת">';
      lb.addEventListener('click', (e) => {
        if (e.target === lb || e.target.classList.contains('bck-lightbox-close')) {
          lb.classList.remove('open');
        }
      });
      document.body.appendChild(lb);
    }
    lb.querySelector('img').src = src;
    lb.classList.add('open');
  }

  function getPublicShareOrigin() {
    const o = (global.location && global.location.origin) ? global.location.origin : '';
    if (!o || /^https?:\/\/(localhost|127\.0\.0\.1)(:\d+)?$/i.test(o)) {
      return 'https://bakai-ii-cloud.onrender.com';
    }
    return o;
  }

  function markdownToCleanText(rawMd) {
    let s = String(rawMd || '').trim();
    if (!s) return '';
    const origin = getPublicShareOrigin();
    s = s.replace(/https?:\/\/(?:www\.)?bakai\.app\b/gi, origin);
    s = s.replace(/\[([^\]]+)\]\(([^)]+)\)/g, (_, label, url) => {
      const full = url.startsWith('/') ? (origin + url) : url;
      return label === full ? full : `${label} (${full})`;
    });
    const out = [];
    for (const line of s.split('\n')) {
      const t = line.trim();
      if (t.startsWith('|') && t.endsWith('|')) {
        const cells = t.slice(1, -1).split('|').map(c => c.trim());
        if (cells.every(c => /^[:\-]+$/.test(c))) continue;
        out.push(cells.join(' | '));
        continue;
      }
      let ln = line.replace(/^#{1,6}\s+/, '');
      ln = ln.replace(/^[-*]\s+/, '• ');
      ln = ln.replace(/\*\*([^*]+)\*\*/g, '$1').replace(/`([^`]+)`/g, '$1');
      out.push(ln);
    }
    return out.join('\n').replace(/\n{3,}/g, '\n\n').trim();
  }

  function markdownToWhatsapp(rawMd) {
    let s = String(rawMd || '').trim();
    if (!s) return '';
    const origin = getPublicShareOrigin();
    s = s.replace(/https?:\/\/(?:www\.)?bakai\.app\b/gi, origin);
    s = s.replace(/\[([^\]]+)\]\(([^)]+)\)/g, (_, label, url) => {
      const full = url.startsWith('/') ? (origin + url) : url;
      return `${label}: ${full}`;
    });
    const out = [];
    for (const line of s.split('\n')) {
      const t = line.trim();
      if (t.startsWith('|') && t.endsWith('|')) {
        const cells = t.slice(1, -1).split('|').map(c => c.trim());
        if (cells.every(c => /^[:\-]+$/.test(c))) continue;
        out.push('• ' + cells.map(c => c.replace(/\*\*([^*]+)\*\*/g, '$1')).join(' · '));
        continue;
      }
      if (/^#{1,6}\s+/.test(t)) {
        const h = t.replace(/^#{1,6}\s+/, '').replace(/\*\*([^*]+)\*\*/g, '$1');
        out.push('*' + h + '*');
        continue;
      }
      let ln = line.replace(/^[-*]\s+/, '• ');
      ln = ln.replace(/\*\*([^*]+)\*\*/g, '*$1*').replace(/`([^`]+)`/g, '$1');
      out.push(ln);
    }
    return out.join('\n').replace(/\n{3,}/g, '\n\n').trim();
  }

  async function copyText(text, btnEl, rawMode) {
    const clean = rawMode ? String(text || '') : markdownToCleanText(text);
    if (!clean) return false;
    let ok = false;
    try {
      if (navigator.clipboard && navigator.clipboard.writeText) {
        await navigator.clipboard.writeText(clean);
        ok = true;
      }
    } catch (_) {}
    if (!ok) {
      try {
        const ta = document.createElement('textarea');
        ta.value = clean;
        ta.setAttribute('readonly', '');
        ta.style.cssText = 'position:fixed;left:-9999px;top:0;opacity:0;';
        document.body.appendChild(ta);
        ta.select();
        ta.setSelectionRange(0, ta.value.length);
        ok = document.execCommand('copy');
        document.body.removeChild(ta);
      } catch (_) {}
    }
    if (ok) {
      if (btnEl) {
        if (!btnEl.dataset.origText) btnEl.dataset.origText = btnEl.textContent;
        btnEl.textContent = '✓ הועתק';
        clearTimeout(btnEl._copyTimer);
        btnEl._copyTimer = setTimeout(() => {
          btnEl.textContent = btnEl.dataset.origText || '📋 העתק';
        }, 2000);
      }
      showToast('ההודעה הועתקה ללוח');
    } else {
      showToast('לא ניתן להעתיק אוטומטית בדפדפן זה');
    }
    return ok;
  }

  function shareWhatsApp(rawMd) {
    const waFull = markdownToWhatsapp(rawMd);
    if (!waFull) return;
    // Best-effort copy full text so even huge reports can be pasted completely
    try {
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(waFull).catch(() => {});
      }
    } catch (_) {}
    let payload = waFull;
    if (payload.length > 3200) {
      payload = payload.slice(0, 3100).trim() + '\n\n... (ההודעה ארוכה — הנוסח המלא הועתק גם ללוח)';
    }
    const url = 'https://wa.me/?text=' + encodeURIComponent(payload);
    const w = window.open(url, '_blank', 'noopener');
    if (!w) window.location.href = url;
  }

  function renderMessageAttachmentsHtml(atts) {
    if (!Array.isArray(atts) || !atts.length) return '';
    const imgs = [];
    const docs = [];
    atts.forEach((a) => {
      const mime = String(a.mime_type || 'image/jpeg').toLowerCase();
      const b64 = a.data_base64 || '';
      const name = String(a.name || 'קובץ');
      if (mime.startsWith('image/') && b64) {
        const src = b64.startsWith('data:') ? b64 : `data:${mime};base64,${b64}`;
        imgs.push(`<img src="${src.replace(/"/g, '&quot;')}" alt="${name.replace(/"/g, '&quot;')}" loading="lazy">`);
      } else if (a.is_file || !mime.startsWith('image/')) {
        const sz = a.size_bytes ? ` (${Math.max(1, Math.round(a.size_bytes / 1024))} KB)` : '';
        docs.push(`<span class="bck-msg-file">📄 ${name.replace(/</g, '&lt;')}${sz}</span>`);
      }
    });
    return (imgs.length ? `<div class="bck-msg-imgs">${imgs.join('')}</div>` : '') +
           (docs.length ? `<div class="bck-msg-files">${docs.join('')}</div>` : '');
  }

  function wireMessageImages(container) {
    if (!container) return;
    container.querySelectorAll('.bck-msg-imgs img').forEach((img) => {
      if (img.dataset.bckZoomed) return;
      img.dataset.bckZoomed = '1';
      img.addEventListener('click', () => openLightbox(img.src));
    });
  }

  function loadImageFromSource(src) {
    return new Promise((resolve, reject) => {
      const img = new Image();
      img.onload = () => resolve(img);
      img.onerror = () => reject(new Error('שגיאה בטעינת התמונה'));
      img.src = src;
    });
  }

  async function compressImageBlob(blob, filename) {
    const dataUrl = await new Promise((resolve, reject) => {
      const fr = new FileReader();
      fr.onload = () => resolve(fr.result);
      fr.onerror = () => reject(new Error('קריאת הקובץ נכשלה'));
      fr.readAsDataURL(blob);
    });
    const img = await loadImageFromSource(dataUrl);
    let w = img.naturalWidth || img.width || 1024;
    let h = img.naturalHeight || img.height || 768;
    if (w > MAX_IMG_DIM || h > MAX_IMG_DIM) {
      const scale = Math.min(MAX_IMG_DIM / w, MAX_IMG_DIM / h);
      w = Math.max(1, Math.round(w * scale));
      h = Math.max(1, Math.round(h * scale));
    }
    const canvas = document.createElement('canvas');
    canvas.width = w;
    canvas.height = h;
    const ctx = canvas.getContext('2d');
    ctx.drawImage(img, 0, 0, w, h);
    let outUrl = canvas.toDataURL('image/png');
    let mime = 'image/png';
    if (outUrl.length > 380000) {
      outUrl = canvas.toDataURL('image/jpeg', 0.84);
      mime = 'image/jpeg';
    }
    const b64 = outUrl.split(',', 2)[1] || '';
    return {
      mime_type: mime,
      data_base64: b64,
      name: filename || 'screenshot.jpg',
      previewUrl: outUrl,
    };
  }

  function readDocFileBlob(file) {
    return new Promise((resolve, reject) => {
      if (!file) { reject(new Error('No file')); return; }
      if (file.size > 4 * 1024 * 1024) {
        reject(new Error(`הקובץ "${file.name}" גדול מ-4MB`));
        return;
      }
      const r = new FileReader();
      r.onload = () => {
        const res = String(r.result || '');
        const b64 = res.includes(',') ? res.split(',', 2)[1] : res;
        resolve({
          mime_type: file.type || 'application/octet-stream',
          data_base64: b64,
          name: file.name || 'file',
          size_bytes: file.size || 0,
          is_file: true,
        });
      };
      r.onerror = () => reject(new Error('שגיאה בקריאת הקובץ'));
      r.readAsDataURL(file);
    });
  }

  function createAttachmentManager(drawerEl) {
    injectCssOnce();
    const pending = [];
    const inputBar = drawerEl.querySelector('.chat-input-bar');
    const qInput = drawerEl.querySelector('#aiQuestion');
    if (!inputBar) {
      return {
        getPending: () => [],
        clear: () => {},
        addFiles: async () => {},
      };
    }

    let previewBar = drawerEl.querySelector('#bckPreviewBar');
    if (!previewBar) {
      previewBar = document.createElement('div');
      previewBar.id = 'bckPreviewBar';
      previewBar.className = 'bck-preview-bar';
      inputBar.parentNode.insertBefore(previewBar, inputBar);
    }

    let fileInput = drawerEl.querySelector('#bckFileInput');
    if (!fileInput) {
      fileInput = document.createElement('input');
      fileInput.id = 'bckFileInput';
      fileInput.type = 'file';
      fileInput.accept = 'image/*';
      fileInput.multiple = true;
      fileInput.style.display = 'none';
      drawerEl.appendChild(fileInput);
    }

    let docInput = drawerEl.querySelector('#bckDocInput');
    if (!docInput) {
      docInput = document.createElement('input');
      docInput.id = 'bckDocInput';
      docInput.type = 'file';
      docInput.accept = '.csv,.xlsx,.xls,.pdf,.docx,.doc,.txt,.json,.tsv,.xml,.dat,.md,.log,image/*';
      docInput.multiple = true;
      docInput.style.display = 'none';
      drawerEl.appendChild(docInput);
    }

    let wrap = drawerEl.querySelector('#bckAttachWrap');
    if (!wrap) {
      wrap = document.createElement('div');
      wrap.id = 'bckAttachWrap';
      wrap.className = 'bck-attach-wrap';
      const canDisplayMedia = !!(navigator.mediaDevices && navigator.mediaDevices.getDisplayMedia);
      wrap.innerHTML = `
        <div class="bck-attach-menu" id="bckAttachMenu">
          <button type="button" class="bck-attach-item" id="bckPickDocBtn">📎 צרף קובץ (Excel, CSV, PDF, Word)</button>
          <button type="button" class="bck-attach-item" id="bckPickFileBtn">📷 צלם / בחר תמונה או צילום</button>
          ${canDisplayMedia ? '<button type="button" class="bck-attach-item" id="bckScreenCapBtn">🖥️ לכידת מסך מיידית</button>' : ''}
          <div style="font-size:11px;color:#64748B;padding:4px 10px;">טיפ: במחשב אפשר גם להדביק תמונה (Ctrl+V)</div>
        </div>
        <button type="button" class="bck-attach-btn" id="bckAttachBtn" title="צרף קובץ, תמונה או לכידת מסך" aria-label="צרף קובץ או תמונה">
          <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
            <path d="m21.44 11.05-9.19 9.19a6 6 0 0 1-8.49-8.49l8.57-8.57A4 4 0 1 1 18 8.84l-8.59 8.57a2 2 0 0 1-2.83-2.83l8.49-8.48"/>
          </svg>
        </button>
      `;
      const sendBtn = inputBar.querySelector('#aiSendBtn');
      if (sendBtn) inputBar.insertBefore(wrap, sendBtn);
      else inputBar.appendChild(wrap);
    }

    const menuEl = wrap.querySelector('#bckAttachMenu');
    const btnEl = wrap.querySelector('#bckAttachBtn');
    const pickDocBtn = wrap.querySelector('#bckPickDocBtn');
    const pickBtn = wrap.querySelector('#bckPickFileBtn');
    const capBtn = wrap.querySelector('#bckScreenCapBtn');

    function renderPreview() {
      previewBar.innerHTML = '';
      if (!pending.length) {
        previewBar.classList.remove('open');
        btnEl.classList.remove('has-files');
        const oldBadge = btnEl.querySelector('.bck-attach-badge');
        if (oldBadge) oldBadge.remove();
        return;
      }
      previewBar.classList.add('open');
      btnEl.classList.add('has-files');
      let badge = btnEl.querySelector('.bck-attach-badge');
      if (!badge) {
        badge = document.createElement('span');
        badge.className = 'bck-attach-badge';
        btnEl.appendChild(badge);
      }
      badge.textContent = String(pending.length);

      pending.forEach((item, idx) => {
        const card = document.createElement('div');
        if (item.is_file) {
          card.className = 'bck-file-thumb';
          const kb = Math.max(1, Math.round((item.size_bytes || 0) / 1024));
          card.innerHTML = `<span>📄 ${String(item.name || '').replace(/</g, '&lt;')} (${kb} KB)</span><button type="button" class="bck-thumb-remove" title="הסר">✕</button>`;
        } else {
          card.className = 'bck-thumb';
          card.innerHTML = `<img src="${item.previewUrl}" alt="${item.name}"><button type="button" class="bck-thumb-remove" title="הסר">✕</button>`;
          card.querySelector('img').addEventListener('click', () => openLightbox(item.previewUrl));
        }
        card.querySelector('.bck-thumb-remove').addEventListener('click', () => {
          pending.splice(idx, 1);
          renderPreview();
        });
        previewBar.appendChild(card);
      });
    }

    async function addFiles(fileList) {
      const files = Array.from(fileList || []).filter(Boolean);
      if (!files.length) return;
      for (const f of files) {
        if (pending.length >= MAX_ATTACHMENTS) {
          showToast(`אפשר לצרף עד ${MAX_ATTACHMENTS} קבצים בהודעה`);
          break;
        }
        try {
          if (String(f.type || '').startsWith('image/')) {
            const item = await compressImageBlob(f, f.name || 'image.jpg');
            pending.push(item);
          } else {
            const item = await readDocFileBlob(f);
            pending.push(item);
          }
        } catch (err) {
          showToast('לא ניתן לצרף את הקובץ: ' + (err.message || ''));
        }
      }
      renderPreview();
    }

    async function captureScreen() {
      menuEl.classList.remove('open');
      if (!(navigator.mediaDevices && navigator.mediaDevices.getDisplayMedia)) {
        fileInput.click();
        return;
      }
      let stream = null;
      try {
        stream = await navigator.mediaDevices.getDisplayMedia({ video: { cursor: 'always' }, audio: false });
        const track = stream.getVideoTracks()[0];
        const video = document.createElement('video');
        video.srcObject = stream;
        video.muted = true;
        await video.play();
        await new Promise(r => setTimeout(r, 150));
        const vw = video.videoWidth || 1280;
        const vh = video.videoHeight || 720;
        const scale = Math.min(1, MAX_IMG_DIM / Math.max(vw, vh));
        const cw = Math.max(1, Math.round(vw * scale));
        const ch = Math.max(1, Math.round(vh * scale));
        const canvas = document.createElement('canvas');
        canvas.width = cw;
        canvas.height = ch;
        canvas.getContext('2d').drawImage(video, 0, 0, cw, ch);
        if (track) track.stop();
        stream.getTracks().forEach(t => t.stop());
        const blob = await new Promise(res => canvas.toBlob(res, 'image/jpeg', 0.86));
        if (blob) {
          await addFiles([new File([blob], 'screen_capture.jpg', { type: 'image/jpeg' })]);
          showToast('לכידת המסך צורפה לצ׳אט');
          if (qInput) qInput.focus();
        }
      } catch (err) {
        if (stream) stream.getTracks().forEach(t => t.stop());
        if (err && err.name !== 'AbortError' && err.name !== 'NotAllowedError') {
          showToast('לכידת המסך בוטלה או לא זמינה במכשיר זה');
        }
      }
    }

    btnEl.addEventListener('click', (e) => {
      e.stopPropagation();
      menuEl.classList.toggle('open');
    });
    document.addEventListener('click', (e) => {
      if (!wrap.contains(e.target)) menuEl.classList.remove('open');
    });
    if (pickDocBtn) {
      pickDocBtn.addEventListener('click', () => {
        menuEl.classList.remove('open');
        docInput.value = '';
        docInput.click();
      });
    }
    pickBtn.addEventListener('click', () => {
      menuEl.classList.remove('open');
      fileInput.value = '';
      fileInput.click();
    });
    if (capBtn) capBtn.addEventListener('click', captureScreen);
    fileInput.addEventListener('change', () => addFiles(fileInput.files));
    docInput.addEventListener('change', () => addFiles(docInput.files));

    drawerEl.addEventListener('paste', (e) => {
      const items = (e.clipboardData && e.clipboardData.items) ? Array.from(e.clipboardData.items) : [];
      const imgFiles = items.filter(it => it.type && it.type.startsWith('image/')).map(it => it.getAsFile()).filter(Boolean);
      if (imgFiles.length) {
        e.preventDefault();
        addFiles(imgFiles);
        showToast('התמונה הודבקה מהלוח');
      }
    });

    return {
      getPending: () => pending.map(p => ({ mime_type: p.mime_type, data_base64: p.data_base64, name: p.name, size_bytes: p.size_bytes || 0, is_file: !!p.is_file })),
      getPendingFull: () => pending.slice(),
      clear: () => { pending.length = 0; renderPreview(); },
      addFiles,
    };
  }

  function createSyncController(cfg) {
    let pollTimer = null;
    let syncing = false;

    async function tick() {
      const drawer = document.getElementById('aiDrawer');
      if (!drawer || !drawer.classList.contains('open')) return;
      if (document.hidden || syncing || cfg.isSending()) return;
      syncing = true;
      try {
        await cfg.onSync();
      } catch (_) {
      } finally {
        syncing = false;
      }
    }

    function start() {
      stop();
      pollTimer = setInterval(tick, cfg.intervalMs || 4000);
    }

    function stop() {
      if (pollTimer) {
        clearInterval(pollTimer);
        pollTimer = null;
      }
    }

    document.addEventListener('visibilitychange', () => {
      if (!document.hidden) tick();
    });
    global.addEventListener('focus', () => { tick(); });

    return { start, stop, tick };
  }

  function createChatController(opts) {
    const cache = [];
    let attachMgr = null;
    let syncCtrl = null;
    let loadedSessionId = '';
    let loadedMinSeq = 0;
    let loadedMaxSeq = 0;
    let loadedMsgCount = 0;
    let totalMsgCount = 0;
    let knownUpdatedAt = '';
    let isSending = false;
    let isDraftNewSession = false;
    let pendingContinueContext = null;
    let cachedSessionsList = [];
    let pendingDelete = null;
    let activeAbortCtrl = null;
    let userStoppedActive = false;
    let _canSelectModel = false;
    let lastFarmId = opts.getFarmId();
    const brandingCache = {};
    let logoInputEl = null;

    function closeAllActionMenus() {
      document.querySelectorAll('#aiDrawer .bck-act-popover.open').forEach((m) => m.classList.remove('open'));
      document.querySelectorAll('#aiDrawer .bck-icon-act.active').forEach((b) => b.classList.remove('active'));
    }
    if (!global.__bckActionMenuDocBound) {
      global.__bckActionMenuDocBound = true;
      document.addEventListener('click', (ev) => {
        if (!ev.target || !ev.target.closest || !ev.target.closest('.bck-act-menu-wrap')) {
          document.querySelectorAll('#aiDrawer .bck-act-popover.open').forEach((m) => m.classList.remove('open'));
          document.querySelectorAll('#aiDrawer .bck-icon-act.active').forEach((b) => b.classList.remove('active'));
        }
      });
      document.addEventListener('keydown', (ev) => {
        if (ev.key === 'Escape') {
          document.querySelectorAll('#aiDrawer .bck-act-popover.open').forEach((m) => m.classList.remove('open'));
          document.querySelectorAll('#aiDrawer .bck-icon-act.active').forEach((b) => b.classList.remove('active'));
          const p = document.getElementById('bckSessionsPanel');
          const b = document.getElementById('bckSessionsBackdrop');
          if (p) p.classList.remove('open');
          if (b) b.classList.remove('open');
          const m = document.getElementById('bckDeleteModal');
          if (m) m.classList.remove('open');
        }
      });
    }
    global.addEventListener('beforeunload', () => {
      if (pendingDelete) {
        const pd = pendingDelete;
        pendingDelete = null;
        clearTimeout(pd.timerId);
        try {
          fetch(`/api/farms/${encodeURIComponent(pd.farmId)}/chat/sessions/${encodeURIComponent(pd.sid)}`, {
            method: 'DELETE',
            credentials: 'same-origin',
            keepalive: true,
            headers: opts.getAuthHeaders(),
          });
        } catch (_) {}
      }
    });

    function getFarmTheme(fid) {
      const id = String(fid || '').trim();
      if (id === '0320013') {
        return {
          bg: 'linear-gradient(135deg, #DBEAFE 0%, #EFF6FF 100%)',
          border: '#3B82F6', text: '#1E3A8A', pillBg: '#1D4ED8', emoji: '🐄',
        };
      }
      if (id === '155100') {
        return {
          bg: 'linear-gradient(135deg, #D1FAE5 0%, #ECFDF5 100%)',
          border: '#10B981', text: '#064E3B', pillBg: '#047857', emoji: '🌿',
        };
      }
      if (id.toUpperCase() === 'MAIN') {
        return {
          bg: 'linear-gradient(135deg, #FEF3C7 0%, #FFFBEB 100%)',
          border: '#D97706', text: '#78350F', pillBg: '#B45309', emoji: '👑',
        };
      }
      const pool = [
        { bg: 'linear-gradient(135deg, #EDE9FE 0%, #F5F3FF 100%)', border: '#8B5CF6', text: '#4C1D95', pillBg: '#6D28D9', emoji: '🐮' },
        { bg: 'linear-gradient(135deg, #CCFBF1 0%, #F0FDFA 100%)', border: '#14B8A6', text: '#134E4A', pillBg: '#0F766E', emoji: '🐄' },
        { bg: 'linear-gradient(135deg, #FCE7F3 0%, #FDF2F8 100%)', border: '#EC4899', text: '#831843', pillBg: '#BE185D', emoji: '🐄' },
      ];
      let h = 0;
      for (let i = 0; i < id.length; i++) h = ((h * 31) + id.charCodeAt(i)) >>> 0;
      return pool[h % pool.length];
    }

    function resizeBrandImage(file) {
      return new Promise((resolve, reject) => {
        const reader = new FileReader();
        reader.onerror = () => reject(new Error('שגיאה בקריאת הקובץ'));
        reader.onload = () => {
          const img = new Image();
          img.onerror = () => reject(new Error('קובץ תמונה לא תקין'));
          img.onload = () => {
            const maxDim = 220;
            const scale = Math.min(1, maxDim / Math.max(img.width || 1, img.height || 1));
            const w = Math.max(1, Math.round((img.width || 1) * scale));
            const h = Math.max(1, Math.round((img.height || 1) * scale));
            const canvas = document.createElement('canvas');
            canvas.width = w;
            canvas.height = h;
            const ctx = canvas.getContext('2d');
            if (!ctx) { reject(new Error('Canvas unavailable')); return; }
            ctx.drawImage(img, 0, 0, w, h);
            const isPng = String(file.type || '').toLowerCase().includes('png');
            let out = canvas.toDataURL(isPng ? 'image/png' : 'image/jpeg', 0.86);
            if (out.length > 420000) out = canvas.toDataURL('image/jpeg', 0.8);
            resolve(out);
          };
          img.src = String(reader.result || '');
        };
        reader.readAsDataURL(file);
      });
    }

    function ensureLogoInput(onPickFile) {
      if (!logoInputEl) {
        logoInputEl = document.createElement('input');
        logoInputEl.type = 'file';
        logoInputEl.accept = 'image/*';
        logoInputEl.style.display = 'none';
        document.body.appendChild(logoInputEl);
      }
      logoInputEl.onchange = () => {
        const f = logoInputEl.files && logoInputEl.files[0];
        logoInputEl.value = '';
        if (f && onPickFile) onPickFile(f);
      };
      return logoInputEl;
    }

    function renderFarmIdentityBar(info) {
      const drawer = document.getElementById('aiDrawer');
      if (!drawer) return;
      injectCssOnce();
      const fid = String((info && info.farm_id) || opts.getFarmId() || '').trim();
      const fname = String((info && info.farm_name) || (fid.toUpperCase() === 'MAIN' ? 'בקאי ראשי — כל הרפתות' : `משק ${fid}`));
      const logoUrl = (info && info.logo_data_url) ? String(info.logo_data_url) : '';
      const canEdit = !!(info && info.can_edit && fid.toUpperCase() !== 'MAIN');
      const th = getFarmTheme(fid);

      drawer.style.borderTop = `4px solid ${th.border}`;
      let bar = document.getElementById('bckFarmIdentityBar');
      if (!bar) {
        bar = document.createElement('div');
        bar.id = 'bckFarmIdentityBar';
        bar.className = 'bck-farm-bar';
        const anchor = drawer.querySelector('.chat-toolbar') || drawer.querySelector('.starter-chips') || drawer.querySelector('.drawer-body');
        if (anchor && anchor.parentNode === drawer) drawer.insertBefore(bar, anchor);
        else drawer.insertBefore(bar, drawer.firstChild);
      }
      bar.style.background = th.bg;
      bar.style.borderBottomColor = th.border;
      bar.style.color = th.text;

      const avatarInner = logoUrl
        ? `<img src="${opts.esc(logoUrl)}" alt="${opts.esc(fname)}" title="לחץ להגדלת לוגו הרפת" />`
        : `<span class="bck-farm-avatar-fallback">${th.emoji}</span>`;

      let actionsHtml = '';
      if (canEdit) {
        if (!logoUrl) {
          actionsHtml = `<button type="button" class="bck-farm-logo-cta" data-act="upload-logo" title="העלה לוגו או תמונת רפת לזיהוי מהיר בצ׳אט">📷 העלה תמונה / לוגו לרפת</button>`;
        } else {
          actionsHtml =
            `<button type="button" class="bck-farm-logo-edit" data-act="upload-logo" title="החלף תמונת רפת">🖼️ החלף</button>` +
            `<button type="button" class="bck-farm-logo-edit" data-act="remove-logo" title="הסר תמונת רפת">🗑️</button>`;
        }
      }

      bar.innerHTML =
        `<div class="bck-farm-left">
           <div class="bck-farm-avatar" style="border-color:${th.border};color:${th.text};">${avatarInner}</div>
           <div class="bck-farm-meta">
             <div class="bck-farm-title-row">
               <span class="bck-farm-name">${opts.esc(fname)}</span>
               <span class="bck-farm-code-pill" style="background:${th.pillBg};">${fid.toUpperCase() === 'MAIN' ? 'MAIN' : 'משק ' + opts.esc(fid)}</span>
             </div>
             <div class="bck-farm-sub">${fid.toUpperCase() === 'MAIN' ? 'תצוגת על חוצת־רפתות · בקאי ראשי' : (logoUrl ? 'מזהה משק פעיל בצ׳אט ובחלון העדר' : 'הוסף תמונה/לוגו משקי לזיהוי מיידי של הרפת')}</div>
           </div>
         </div>
         <div class="bck-farm-actions">${actionsHtml}</div>`;

      const imgEl = bar.querySelector('.bck-farm-avatar img');
      if (imgEl) imgEl.addEventListener('click', () => openLightbox(logoUrl));

      const upBtn = bar.querySelector('[data-act="upload-logo"]');
      if (upBtn) {
        upBtn.addEventListener('click', () => {
          const inp = ensureLogoInput(async (file) => {
            upBtn.disabled = true;
            const prevTxt = upBtn.textContent;
            upBtn.textContent = 'מעלה...';
            try {
              const dataUrl = await resizeBrandImage(file);
              const saved = await opts.fetchJson(`/api/farms/${encodeURIComponent(fid)}/branding`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ logo_data_url: dataUrl }),
              });
              brandingCache[fid] = saved;
              renderFarmIdentityBar(saved);
              global.dispatchEvent(new CustomEvent('bakai:farmBrandingUpdated', { detail: saved }));
              showToast('תמונת/לוגו הרפת נשמרה בהצלחה ✓');
            } catch (err) {
              showToast((err && err.message) || 'שגיאה בשמירת תמונת הרפת');
              upBtn.disabled = false;
              upBtn.textContent = prevTxt;
            }
          });
          inp.click();
        });
      }
      const delBtn = bar.querySelector('[data-act="remove-logo"]');
      if (delBtn) {
        delBtn.addEventListener('click', async () => {
          if (!global.confirm(`להסיר את תמונת/לוגו הרפת (${fname})?`)) return;
          delBtn.disabled = true;
          try {
            const saved = await opts.fetchJson(`/api/farms/${encodeURIComponent(fid)}/branding`, {
              method: 'POST',
              headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify({ logo_data_url: null }),
            });
            brandingCache[fid] = saved;
            renderFarmIdentityBar(saved);
            global.dispatchEvent(new CustomEvent('bakai:farmBrandingUpdated', { detail: saved }));
            showToast('התמונה הוסרה');
          } catch (_) {
            showToast('לא ניתן להסיר כעת');
            delBtn.disabled = false;
          }
        });
      }
    }

    async function refreshFarmIdentityBar(forceFetch) {
      const fid = String(opts.getFarmId() || '').trim();
      if (!fid) return;
      if (!forceFetch && brandingCache[fid]) {
        renderFarmIdentityBar(brandingCache[fid]);
        return;
      }
      renderFarmIdentityBar(brandingCache[fid] || { farm_id: fid, farm_name: fid.toUpperCase() === 'MAIN' ? 'בקאי ראשי' : `משק ${fid}`, logo_data_url: null, can_edit: false });
      try {
        const info = await opts.fetchJson(`/api/farms/${encodeURIComponent(fid)}/branding`);
        if (info && info.farm_id) {
          brandingCache[fid] = info;
          if (String(opts.getFarmId() || '') === fid) renderFarmIdentityBar(info);
        }
      } catch (_) {}
    }

    function storageKey() { return `${opts.chatStoragePrefix || 'bakai_chat_session'}_${opts.getFarmId()}`; }
    function manualKey() { return `bakai_chat_manual_${opts.getFarmId()}`; }

    function getSessionId() { return localStorage.getItem(storageKey()) || ''; }
    function setSessionId(id) {
      if (id) localStorage.setItem(storageKey(), id);
      else localStorage.removeItem(storageKey());
    }
    function isManualPick() { return localStorage.getItem(manualKey()) === '1'; }
    function setManualPick(flag) {
      if (flag) localStorage.setItem(manualKey(), '1');
      else localStorage.removeItem(manualKey());
    }

    function ensureAttachMgr() {
      const drawer = document.getElementById('aiDrawer');
      if (!drawer) return null;
      if (!attachMgr) attachMgr = createAttachmentManager(drawer);
      return attachMgr;
    }

    function ensureSyncCtrl() {
      if (!syncCtrl) {
        syncCtrl = createSyncController({
          intervalMs: 4000,
          isSending: () => isSending,
          onSync: () => syncFromServer(false),
        });
      }
      return syncCtrl;
    }

    function updateMemoryInfo(total) {
      const n = Number(total || loadedMsgCount || 0);
      const drawer = document.getElementById('aiDrawer');
      if (drawer) drawer.classList.toggle('bck-has-history', n > 0);
      const el = document.getElementById('chatMemoryInfo');
      if (!el) return;
      el.textContent = n
        ? `שיחה אינסופית מסונכרנת בין מכשירים · ${n} הודעות`
        : 'שיחה אינסופית מסונכרנת בין מחשב לטלפון';
    }

    function bindBotActionsHtml(idx) {
      const htmlItem = opts.includeHtmlExport
        ? `<button type="button" class="bck-act-menu-item" data-act="export" data-mode="html" data-idx="${idx}">🌐 HTML</button>`
        : '';
      const openWinItem = `<button type="button" class="bck-act-menu-item" data-act="export" data-mode="view" data-idx="${idx}">🔗 פתח בחלון נפרד</button>`;
      return `
        <div class="msg-actions bck-actions-compact">
          <button type="button" class="bck-icon-act" data-act="copy" data-idx="${idx}" title="העתק תשובה" aria-label="העתק תשובה">
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="9" y="9" width="13" height="13" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/></svg>
          </button>
          <span class="bck-act-menu-wrap">
            <button type="button" class="bck-icon-act" data-act="share-menu" data-idx="${idx}" title="שיתוף" aria-label="שיתוף">
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="18" cy="5" r="3"/><circle cx="6" cy="12" r="3"/><circle cx="18" cy="19" r="3"/><line x1="8.59" y1="13.51" x2="15.42" y2="17.49"/><line x1="15.41" y1="6.51" x2="8.59" y2="10.49"/></svg>
            </button>
            <div class="bck-act-popover bck-share-menu">
              <button type="button" class="bck-act-menu-item" data-act="whatsapp" data-idx="${idx}">📲 וואטסאפ</button>
              <button type="button" class="bck-act-menu-item" data-act="export" data-mode="view" data-idx="${idx}">📄 שלח כ־PDF</button>
              <button type="button" class="bck-act-menu-item" data-act="copy" data-idx="${idx}">📋 העתק</button>
            </div>
          </span>
          <button type="button" class="bck-icon-act" data-act="continue-new" data-idx="${idx}" title="המשך לשיחה חדשה מהנקודה הזו" aria-label="המשך לשיחה חדשה">
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/><line x1="12" y1="8" x2="12" y2="14"/><line x1="9" y1="11" x2="15" y2="11"/></svg>
          </button>
          <span class="bck-act-menu-wrap">
            <button type="button" class="bck-icon-act" data-act="more-menu" data-idx="${idx}" title="פעולות נוספות" aria-label="פעולות נוספות">
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="5" r="1.4"/><circle cx="12" cy="12" r="1.4"/><circle cx="12" cy="19" r="1.4"/></svg>
            </button>
            <div class="bck-act-popover bck-more-menu">
              <button type="button" class="bck-act-menu-item" data-act="export" data-mode="docx" data-idx="${idx}">📄 Word</button>
              <button type="button" class="bck-act-menu-item" data-act="export" data-mode="csv" data-idx="${idx}">📊 Excel</button>
              ${htmlItem}
              ${openWinItem}
            </div>
          </span>
        </div>`;
    }

    function wireActionButtons(container) {
      container.querySelectorAll('[data-act]').forEach((btn) => {
        if (btn.dataset.bckBound) return;
        btn.dataset.bckBound = '1';
        btn.addEventListener('click', (ev) => {
          const idx = Number(btn.dataset.idx);
          const raw = cache[idx] || '';
          const act = btn.dataset.act;
          if (act === 'share-menu' || act === 'more-menu') {
            ev.stopPropagation();
            const wrap = btn.closest('.bck-act-menu-wrap');
            const pop = wrap && wrap.querySelector('.bck-act-popover');
            const wasOpen = pop && pop.classList.contains('open');
            closeAllActionMenus();
            if (pop && !wasOpen) {
              pop.classList.add('open');
              btn.classList.add('active');
            }
            return;
          }
          closeAllActionMenus();
          btn.classList.add('bck-clicked-pulse');
          setTimeout(() => btn.classList.remove('bck-clicked-pulse'), 320);
          if (act === 'copy') copyText(raw, btn, btn.dataset.raw === '1');
          else if (act === 'whatsapp') { showToast('פותח WhatsApp...'); shareWhatsApp(raw); }
          else if (act === 'export') exportMessage(raw, btn.dataset.mode, btn);
          else if (act === 'continue-new') {
            const firstLine = String(raw || '').split('\n').map(x => x.trim().replace(/[#*`]/g, '')).find(Boolean) || '';
            startNewSession({
              continueCtx: {
                excerpt: String(raw || '').slice(0, 2200),
                preview: firstLine.slice(0, 90) || 'תשובה קודמת',
              },
            });
          } else if (act === 'retry') send(btn.dataset.retryQ || '');
          else if (act === 'suggest') send(btn.dataset.suggestQ || '');
        });
      });
      container.querySelectorAll('a.chat-report-link, button.tag-link').forEach((lnk) => {
        if (lnk.dataset.bckLinkBound) return;
        lnk.dataset.bckLinkBound = '1';
        lnk.addEventListener('click', () => {
          lnk.classList.add('bck-clicked-pulse');
          setTimeout(() => lnk.classList.remove('bck-clicked-pulse'), 550);
          if (lnk.classList.contains('tag-link')) {
            showToast(`⏳ פותח כרטיס פרה ${lnk.textContent.trim()}...`, 1600);
          } else {
            showToast(`⏳ פותח ${lnk.textContent.trim().slice(0, 32) || 'קישור'}...`, 1800);
          }
        });
      });
    }

    async function exportMessage(raw, mode, triggerBtn) {
      if (!raw || !raw.trim()) return;
      const origHtml = triggerBtn ? triggerBtn.innerHTML : '';
      if (triggerBtn) {
        triggerBtn.disabled = true;
        triggerBtn.innerHTML = '⏳ מפיק...';
      }
      showToast('⏳ מכין קובץ דוח...');
      const firstLine = raw.split('\n').map(x => x.trim()).find(Boolean) || 'דוח BakAI-II';
      const title = firstLine.replace(/[#*`]/g, '').slice(0, 60) || 'דוח BakAI-II';
      const isHtmlWin = mode === 'html';
      const isView = mode === 'view' || isHtmlWin;
      const popup = isHtmlWin
        ? window.open('about:blank', '_blank', 'width=1020,height=820,resizable=yes,scrollbars=yes')
        : (mode === 'view' ? window.open('about:blank', '_blank') : null);
      try {
        const data = await opts.fetchJson(`/api/farms/${opts.getFarmId()}/reports/from-text`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ title, markdown_content: raw }),
        });
        showToast('✓ הדוח מוכן');
        if (isView) {
          if (popup) { popup.location.href = data.view_url; popup.focus(); }
          else window.open(data.view_url, '_blank', 'noopener');
        } else {
          window.location.href = data[mode + '_url'];
        }
      } catch (err) {
        if (popup) popup.close();
        alert('שגיאה בהפקת דוח: ' + err.message);
      } finally {
        if (triggerBtn) {
          triggerBtn.disabled = false;
          triggerBtn.innerHTML = origHtml;
        }
      }
    }

    function buildMsgBadgeHtml(msgNum, createdAt, meta) {
      const tsText = formatMsgDateTime(createdAt);
      const modelTxt = meta && meta.model ? String(meta.model) : '';
      const verTxt = (meta && meta.verified) ? '✓ מאומת' : '';
      if (!msgNum && !tsText && !modelTxt) return '';
      const numAttr = msgNum ? ` data-num="${msgNum}"` : '';
      const numPart = msgNum ? `<span>#${msgNum}</span>` : '';
      const tsPart = tsText ? `<span class="msg-ts">${opts.esc(tsText)}</span>` : '';
      const modPart = modelTxt ? `<span class="msg-ts" dir="ltr" style="opacity:0.8;">${opts.esc(modelTxt)}${verTxt ? ' · ' + verTxt : ''}</span>` : '';
      return `<div class="msg-num-badge"${numAttr}>${numPart}${tsPart}${modPart}</div>`;
    }

    function buildSuggestionsHtml(meta) {
      const list = (meta && Array.isArray(meta.suggestions)) ? meta.suggestions : [];
      if (!list.length) return '';
      const btns = list.slice(0, 3).map((s) => {
        const lbl = opts.esc(String((s && s.label) || '').trim());
        const prm = opts.esc(String((s && s.prompt) || (s && s.label) || '').trim());
        if (!lbl || !prm) return '';
        return `<button type="button" class="bck-suggest-chip" data-act="suggest" data-suggest-q="${prm}">${lbl}</button>`;
      }).filter(Boolean).join('');
      if (!btns) return '';
      return `<div class="bck-suggest-wrap"><span class="bck-suggest-lbl">💡 המשך מומלץ בלחיצה:</span>${btns}</div>`;
    }

    function enhanceInlineCattleEyeVideos(container) {
      container.querySelectorAll('a[href*="/cattleeye-video/play"]').forEach((lnk) => {
        if (lnk.dataset.bckVidEnhanced || lnk.closest('.bck-inline-vid-card')) return;
        lnk.dataset.bckVidEnhanced = '1';
        const src = lnk.getAttribute('href') || '';
        if (!src) return;
        const lbl = (lnk.textContent || 'סרטון CattleEye').trim();
        const card = document.createElement('div');
        card.className = 'bck-inline-vid-card';
        card.innerHTML =
          `<button type="button" class="bck-lazy-vid-btn">` +
            `<span>${opts.esc(lbl)}</span>` +
            `<span class="bck-lazy-vid-pill">▶️ נגן סרטון</span>` +
          `</button>`;
        const playBtn = card.querySelector('.bck-lazy-vid-btn');
        if (playBtn) {
          playBtn.addEventListener('click', () => {
            card.innerHTML =
              `<video controls autoplay playsinline preload="metadata" src="${opts.esc(src)}"></video>` +
              `<div class="bck-inline-vid-bar"><span>${opts.esc(lbl)}</span><a href="${opts.esc(src)}" target="_blank" rel="noopener">↗ מסך מלא</a></div>`;
          });
        }
        lnk.replaceWith(card);
      });
    }

    function setBotContent(div, content, msgNum, seq, createdAt, meta) {
      const raw = String(content || '').replace(/<<<\s*SUGGESTIONS[\s\S]*$/i, '').trim();
      const idx = cache.push(raw) - 1;
      const badge = buildMsgBadgeHtml(msgNum, createdAt, meta);
      const msgLang = (meta && meta.lang) || detectChatLangFromText(raw, 'auto');
      div.className = 'msg bot';
      div.dir = dirForChatLang(msgLang);
      div.style.textAlign = msgLang === 'he' ? 'right' : 'left';
      if (seq) div.dataset.seq = String(seq);
      div.innerHTML = badge + opts.renderBotMarkdown(raw) + buildSuggestionsHtml(meta) + bindBotActionsHtml(idx);
      enhanceInlineCattleEyeVideos(div);
      wireActionButtons(div);
      if (global.BakaiAgentVoice) global.BakaiAgentVoice.enhanceBotMessage(div, raw);
    }

    function buildMsgEl(role, content, msgNum, attachments, seq, createdAt) {
      const div = document.createElement('div');
      div.className = 'msg ' + (role === 'user' ? 'user' : 'bot');
      if (seq) div.dataset.seq = String(seq);
      if (role === 'user') {
        const raw = String(content || '');
        const idx = cache.push(raw) - 1;
        const attHtml = renderMessageAttachmentsHtml(attachments);
        div.innerHTML =
          buildMsgBadgeHtml(msgNum, createdAt) +
          attHtml +
          `<div class="bck-user-text">${opts.esc(raw)}</div>` +
          `<div class="bck-user-actions">
             <button type="button" class="msg-action-btn" data-act="copy" data-raw="1" data-idx="${idx}">📋 העתק</button>
             <button type="button" class="msg-action-btn" data-act="whatsapp" data-idx="${idx}">📲 ווטסאפ</button>
           </div>`;
        wireActionButtons(div);
        wireMessageImages(div);
      } else {
        setBotContent(div, content, msgNum, seq, createdAt);
      }
      return div;
    }

    function updateOlderBanner(box, hasMore) {
      const existing = box.querySelector('.bck-load-older-wrap');
      if (existing) existing.remove();
      if (!hasMore) return;
      const wrap = document.createElement('div');
      wrap.className = 'bck-load-older-wrap';
      wrap.innerHTML = '<button type="button" class="bck-load-older-btn">⬆️ טען הודעות קודמות</button>';
      wrap.querySelector('button').addEventListener('click', () => loadOlderMessages());
      box.insertBefore(wrap, box.firstChild);
    }

    async function loadOlderMessages() {
      const sid = getSessionId();
      const box = document.getElementById('chatMessages');
      if (!sid || !box || !loadedMinSeq) return;
      const btn = box.querySelector('.bck-load-older-btn');
      if (btn) { btn.disabled = true; btn.textContent = 'טוען...'; }
      try {
        const prevDistFromBottom = box.scrollHeight - box.scrollTop;
        const data = await opts.fetchJson(
          `/api/farms/${opts.getFarmId()}/chat/sessions/${encodeURIComponent(sid)}?days=0&limit=120&before_seq=${loadedMinSeq}`
        );
        const msgs = data.messages || [];
        const wrap = box.querySelector('.bck-load-older-wrap');
        if (wrap) wrap.remove();
        if (msgs.length) {
          const anchor = box.firstChild;
          const baseIdx = Math.max(0, (totalMsgCount || (loadedMsgCount + msgs.length)) - loadedMsgCount - msgs.length);
          msgs.forEach((m, i) => {
            if (m.seq && box.querySelector(`[data-seq="${m.seq}"]`)) return;
            const el = buildMsgEl(m.role, m.content, baseIdx + i + 1, m.attachments, m.seq, m.created_at);
            box.insertBefore(el, anchor);
          });
          loadedMsgCount += msgs.length;
          const seqs = msgs.map(m => Number(m.seq || 0)).filter(Boolean);
          if (seqs.length) loadedMinSeq = Math.min(loadedMinSeq, ...seqs);
        }
        updateOlderBanner(box, !!data.has_more);
        box.scrollTop = Math.max(0, box.scrollHeight - prevDistFromBottom);
      } catch (_) {
        if (btn) { btn.disabled = false; btn.textContent = '⬆️ טען הודעות קודמות'; }
      }
    }

    async function loadSession(sessionId) {
      const box = document.getElementById('chatMessages');
      if (!box) return;
      loadedSessionId = sessionId || '';
      loadedMinSeq = 0;
      loadedMaxSeq = 0;
      loadedMsgCount = 0;
      totalMsgCount = 0;
      const emptyGreeting = (typeof opts.getEmptyGreeting === 'function')
        ? opts.getEmptyGreeting()
        : 'שלום! אני בקאי. שאל כל שאלה, צרף צילום מסך או תמונה — והשיחה מסונכרנת ברצף אינסופי בין המחשב לטלפון.';
      if (!sessionId) {
        box.innerHTML = `<div class="msg bot bck-welcome-msg">${emptyGreeting}</div>`;
        updateMemoryInfo(0);
        syncDeleteSessionBtnState();
        return;
      }
      try {
        const data = await opts.fetchJson(`/api/farms/${opts.getFarmId()}/chat/sessions/${encodeURIComponent(sessionId)}?days=0&limit=120`);
        const msgs = data.messages || [];
        totalMsgCount = Number(data.total_count || msgs.length || 0);
        knownUpdatedAt = (data.session && data.session.updated_at) || knownUpdatedAt;
        box.innerHTML = '';
        if (!msgs.length) {
          box.innerHTML = `<div class="msg bot bck-welcome-msg">${emptyGreeting}</div>`;
          updateMemoryInfo(0);
          return;
        }
        const startNum = Math.max(0, totalMsgCount - msgs.length);
        msgs.forEach((m, i) => {
          box.appendChild(buildMsgEl(m.role, m.content, startNum + i + 1, m.attachments, m.seq, m.created_at));
        });
        loadedMsgCount = msgs.length;
        const seqs = msgs.map(m => Number(m.seq || 0)).filter(Boolean);
        loadedMinSeq = seqs.length ? Math.min(...seqs) : 0;
        loadedMaxSeq = seqs.length ? Math.max(...seqs) : 0;
        updateOlderBanner(box, !!data.has_more);
        updateMemoryInfo(totalMsgCount);
        box.scrollTop = box.scrollHeight;
      } catch (_) {
        setSessionId('');
        setManualPick(false);
        loadedSessionId = '';
        box.innerHTML = '<div class="msg bot bck-welcome-msg">מתחיל שיחה חדשה. במה אוכל לעזור?</div>';
        updateMemoryInfo(0);
      }
    }

    async function appendNewMessages(sessionId) {
      const box = document.getElementById('chatMessages');
      if (!box || !sessionId) return;
      const nearBottom = (box.scrollHeight - box.scrollTop - box.clientHeight) < 90;
      try {
        const data = await opts.fetchJson(
          `/api/farms/${opts.getFarmId()}/chat/sessions/${encodeURIComponent(sessionId)}?days=0&limit=120&after_seq=${loadedMaxSeq}`
        );
        const msgs = data.messages || [];
        if (data.session && data.session.updated_at) knownUpdatedAt = data.session.updated_at;
        totalMsgCount = Number(data.total_count || totalMsgCount);
        if (!msgs.length) return;
        // Remove empty greeting if first real messages arrived from another device
        if (loadedMsgCount === 0 && box.querySelectorAll('.msg').length <= 1 && !box.querySelector('[data-seq]')) {
          box.innerHTML = '';
        }
        let added = 0;
        msgs.forEach((m) => {
          if (m.seq && box.querySelector(`[data-seq="${m.seq}"]`)) return;
          if (m.role === 'user' && m.seq) {
            const pendingUser = [...box.querySelectorAll('.msg.user:not([data-seq])')].find((el) => {
              const txtEl = el.querySelector('.bck-user-text');
              return txtEl && txtEl.textContent.trim() === String(m.content || '').trim();
            });
            if (pendingUser) {
              pendingUser.dataset.seq = String(m.seq);
              const uBadgeEl = pendingUser.querySelector('.msg-num-badge');
              if (uBadgeEl && m.created_at) {
                const uNumMatch = Number((uBadgeEl.dataset.num) || (uBadgeEl.textContent || '').match(/^#?(\d+)/)?.[1] || 0);
                uBadgeEl.outerHTML = buildMsgBadgeHtml(uNumMatch, m.created_at);
              }
              if (!loadedMinSeq) loadedMinSeq = Number(m.seq);
              loadedMaxSeq = Math.max(loadedMaxSeq, Number(m.seq));
              return;
            }
          }
          if (m.role === 'assistant' && m.seq) {
            const recoverableBot = box.querySelector('.msg.bot[data-recoverable="1"]');
            if (recoverableBot) {
              const badgeEl = recoverableBot.querySelector('.msg-num-badge');
              const bNum = Number((badgeEl && badgeEl.dataset.num) || (badgeEl?.textContent || '').match(/^#?(\d+)/)?.[1] || 0) || (loadedMsgCount + 1);
              recoverableBot.removeAttribute('data-recoverable');
              setBotContent(recoverableBot, m.content, bNum, m.seq, m.created_at);
              if (global.BakaiAgentVoice) global.BakaiAgentVoice.onBotReply(m.content, recoverableBot);
              if (!loadedMinSeq) loadedMinSeq = Number(m.seq);
              loadedMaxSeq = Math.max(loadedMaxSeq, Number(m.seq));
              return;
            }
          }
          const num = (loadedMsgCount + added + 1);
          box.appendChild(buildMsgEl(m.role, m.content, num, m.attachments, m.seq, m.created_at));
          added++;
          if (m.seq) {
            if (!loadedMinSeq) loadedMinSeq = Number(m.seq);
            loadedMaxSeq = Math.max(loadedMaxSeq, Number(m.seq));
          }
        });
        loadedMsgCount += added;
        updateMemoryInfo(Math.max(totalMsgCount, loadedMsgCount));
        if (nearBottom || added > 0) box.scrollTop = box.scrollHeight;
      } catch (_) {}
    }

    async function refreshSessions(selectLatest) {
      const farmId = opts.getFarmId();
      if (farmId !== lastFarmId) {
        lastFarmId = farmId;
        loadedSessionId = '';
        loadedMinSeq = 0;
        loadedMaxSeq = 0;
        loadedMsgCount = 0;
        knownUpdatedAt = '';
      }
      refreshFarmIdentityBar(false);
      try {
        const data = await opts.fetchJson(`/api/farms/${farmId}/chat/sessions?days=0`);
        const sessions = (data.sessions || []).filter(s => !(pendingDelete && pendingDelete.sid === s.session_id));
        cachedSessionsList = sessions;
        const sel = document.getElementById('chatSessionSelect');
        if (sel) {
          sel.innerHTML = '<option value="">+ שיחה חדשה</option>' + sessions.map((s) => {
            const dt = (s.updated_at || '').slice(0, 16).replace('T', ' ');
            return `<option value="${opts.esc(s.session_id)}">${opts.esc(s.title)} (${s.message_count} · ${opts.esc(dt)})</option>`;
          }).join('');
        }
        let curId = getSessionId();
        if (isDraftNewSession && !curId) {
          if (sel) sel.value = '';
          ensureSessionsDrawer();
          renderSessionsDrawerList();
          ensureSessionDeleteButton();
          syncDeleteSessionBtnState();
          return { sessions, currentId: '' };
        }
        const exists = curId && sessions.some(s => s.session_id === curId);
        const top = sessions.find(s => Number(s.message_count || 0) > 0) || sessions[0] || null;
        if ((!curId || !exists) && sessions.length) {
          if (selectLatest) {
            curId = (top || sessions[0]).session_id;
            setSessionId(curId);
            setManualPick(false);
          } else {
            curId = '';
            setSessionId('');
          }
        } else if (!isManualPick() && top && Number(top.message_count || 0) > 0 && top.session_id !== curId) {
          const curSess = sessions.find(s => s.session_id === curId);
          const curUpd = (curSess && curSess.updated_at) || knownUpdatedAt || '';
          if (String(top.updated_at || '') > String(curUpd)) {
            curId = top.session_id;
            setSessionId(curId);
          }
        }
        if (sel) sel.value = curId || '';
        ensureSessionsDrawer();
        renderSessionsDrawerList();
        ensureSessionDeleteButton();
        syncDeleteSessionBtnState();
        return { sessions, currentId: curId };
      } catch (_) {
        return { sessions: [], currentId: getSessionId() };
      }
    }

    async function syncFromServer(forceReload) {
      const { sessions, currentId } = await refreshSessions(!isDraftNewSession);
      if (!currentId) {
        if (!isDraftNewSession && (forceReload || loadedSessionId)) await loadSession('');
        return;
      }
      if (forceReload || loadedSessionId !== currentId) {
        await loadSession(currentId);
        return;
      }
      const srv = sessions.find(s => s.session_id === currentId);
      if (srv && (Number(srv.last_seq || 0) > loadedMaxSeq || Number(srv.message_count || 0) !== totalMsgCount)) {
        if (loadedMaxSeq > 0) await appendNewMessages(currentId);
        else await loadSession(currentId);
      }
    }

    function openSessionsDrawer() {
      ensureSessionsDrawer();
      renderSessionsDrawerList();
      const panel = document.getElementById('bckSessionsPanel');
      const bd = document.getElementById('bckSessionsBackdrop');
      if (panel) panel.classList.add('open');
      if (bd) bd.classList.add('open');
    }

    function closeSessionsDrawer() {
      const panel = document.getElementById('bckSessionsPanel');
      const bd = document.getElementById('bckSessionsBackdrop');
      if (panel) panel.classList.remove('open');
      if (bd) bd.classList.remove('open');
    }

    function updateSessionToggleLabel() {
      const lbl = document.getElementById('bckSessionsToggleLabel');
      if (!lbl) return;
      if (isDraftNewSession || !getSessionId()) {
        lbl.textContent = 'שיחה חדשה';
        return;
      }
      const cur = cachedSessionsList.find(s => s.session_id === getSessionId());
      lbl.textContent = (cur && cur.title) ? cur.title : 'שיחות';
    }

    function renderSessionsDrawerList() {
      updateSessionToggleLabel();
      const listEl = document.getElementById('bckSessionsList');
      if (!listEl) return;
      const curId = getSessionId();
      const visible = cachedSessionsList.filter(s => !(pendingDelete && pendingDelete.sid === s.session_id));
      if (!visible.length) {
        listEl.innerHTML = '<div class="bck-sess-empty">אין עדיין שיחות קודמות.</div>';
        return;
      }
      listEl.innerHTML = visible.map((s) => {
        const dt = String(s.updated_at || '').slice(0, 16).replace('T', ' ');
        const actCls = (s.session_id === curId && !isDraftNewSession) ? ' active' : '';
        return `<button type="button" class="bck-sess-item${actCls}" data-sid="${opts.esc(s.session_id)}">
          <span class="bck-sess-item-title">${opts.esc(s.title || 'שיחה')}</span>
          <span class="bck-sess-item-meta">${Number(s.message_count || 0)} הודעות · ${opts.esc(dt)}</span>
        </button>`;
      }).join('');
      listEl.querySelectorAll('.bck-sess-item').forEach((btn) => {
        btn.addEventListener('click', () => {
          const sid = btn.getAttribute('data-sid') || '';
          closeSessionsDrawer();
          switchSession(sid);
        });
      });
    }

    function ensureSessionsDrawer() {
      const drawer = document.getElementById('aiDrawer');
      const toolbar = drawer && drawer.querySelector('.chat-toolbar');
      const sel = document.getElementById('chatSessionSelect');
      if (!drawer || !toolbar || !sel) return;
      sel.style.display = 'none';
      if (!document.getElementById('bckSessionsToggleBtn')) {
        const tBtn = document.createElement('button');
        tBtn.type = 'button';
        tBtn.id = 'bckSessionsToggleBtn';
        tBtn.className = 'bck-sess-toggle-btn';
        tBtn.title = 'שיחות עבר';
        tBtn.innerHTML = '<span>☰</span><span class="bck-sess-toggle-label" id="bckSessionsToggleLabel">שיחות</span>';
        tBtn.addEventListener('click', openSessionsDrawer);
        sel.insertAdjacentElement('afterend', tBtn);
      }
      if (!document.getElementById('bckSessionsBackdrop')) {
        const bd = document.createElement('div');
        bd.id = 'bckSessionsBackdrop';
        bd.className = 'bck-sessions-backdrop';
        bd.addEventListener('click', closeSessionsDrawer);
        drawer.appendChild(bd);
      }
      if (!document.getElementById('bckSessionsPanel')) {
        const panel = document.createElement('aside');
        panel.id = 'bckSessionsPanel';
        panel.className = 'bck-sessions-panel';
        panel.setAttribute('aria-label', 'היסטוריית שיחות');
        panel.innerHTML = `
          <div class="bck-sess-panel-hdr">
            <span class="bck-sess-panel-title">שיחות</span>
            <button type="button" class="bck-sess-close-btn" id="bckSessionsCloseBtn" aria-label="סגור">✕</button>
          </div>
          <button type="button" class="bck-sess-new-btn" id="bckSessDrawerNewBtn">+ שיחה חדשה</button>
          <hr class="bck-sess-sep" />
          <div class="bck-sess-list-lbl">שיחות עבר</div>
          <div class="bck-sess-list" id="bckSessionsList"></div>
        `;
        drawer.appendChild(panel);
        panel.querySelector('#bckSessionsCloseBtn').addEventListener('click', closeSessionsDrawer);
        panel.querySelector('#bckSessDrawerNewBtn').addEventListener('click', () => {
          closeSessionsDrawer();
          startNewSession();
        });
      }
      updateSessionToggleLabel();
    }

    async function switchSession(id) {
      const target = id || '';
      isDraftNewSession = !target;
      pendingContinueContext = null;
      setSessionId(target);
      renderSessionsDrawerList();
      try {
        const data = await opts.fetchJson(`/api/farms/${opts.getFarmId()}/chat/sessions?days=0`);
        const top = (data.sessions || [])[0];
        setManualPick(!!(target && top && top.session_id !== target));
      } catch (_) {
        setManualPick(false);
      }
      await loadSession(target);
      syncDeleteSessionBtnState();
    }

    function startNewSession(optsArg) {
      const continueCtx = (optsArg && optsArg.continueCtx) || null;
      isDraftNewSession = true;
      pendingContinueContext = continueCtx;
      setManualPick(true);
      setSessionId('');
      loadedSessionId = '';
      loadedMinSeq = 0;
      loadedMaxSeq = 0;
      loadedMsgCount = 0;
      totalMsgCount = 0;
      knownUpdatedAt = '';
      closeSessionsDrawer();
      const sel = document.getElementById('chatSessionSelect');
      if (sel) sel.value = '';
      const box = document.getElementById('chatMessages');
      const drawer = document.getElementById('aiDrawer');
      if (drawer) drawer.classList.toggle('bck-has-history', !!continueCtx);
      if (box) {
        if (continueCtx && continueCtx.excerpt) {
          box.innerHTML = '';
          const banner = document.createElement('div');
          banner.className = 'bck-continue-banner';
          banner.innerHTML = `<div><strong>↪️ ממשיך מתשובה קודמת:</strong> ${opts.esc(continueCtx.preview || '')}<div style="font-size:11.5px;opacity:0.85;margin-top:2px;">שאל שאלת המשך — ההקשר יעבור אוטומטית בהודעה הראשונה.</div></div><button type="button" class="bck-continue-dismiss" title="הסר הקשר">✕</button>`;
          banner.querySelector('.bck-continue-dismiss').addEventListener('click', () => {
            pendingContinueContext = null;
            banner.remove();
            if (drawer) drawer.classList.remove('bck-has-history');
          });
          box.appendChild(banner);
        } else {
          box.innerHTML = `<div class="msg bot bck-welcome-msg">${emptyGreeting}</div>`;
        }
      }
      updateMemoryInfo(0);
      renderSessionsDrawerList();
      syncDeleteSessionBtnState();
      const qEl = document.getElementById('aiQuestion');
      if (qEl) qEl.focus();
    }

    function syncDeleteSessionBtnState() {
      const btn = document.getElementById('bckDeleteSessionBtn');
      if (!btn) return;
      const sel = document.getElementById('chatSessionSelect');
      const sid = (sel && sel.value) || getSessionId() || '';
      btn.disabled = !sid;
      btn.title = sid ? 'מחק את השיחה הנבחרת' : 'אין שיחה שמורה למחיקה';
    }

    async function flushPendingDeleteNow() {
      if (!pendingDelete) return;
      const pd = pendingDelete;
      pendingDelete = null;
      clearTimeout(pd.timerId);
      try {
        await opts.fetchJson(`/api/farms/${encodeURIComponent(pd.farmId)}/chat/sessions/${encodeURIComponent(pd.sid)}`, {
          method: 'DELETE',
        });
      } catch (_) {}
    }

    function showDeleteConfirmModal(title, onConfirm) {
      let modal = document.getElementById('bckDeleteModal');
      if (!modal) {
        modal = document.createElement('div');
        modal.id = 'bckDeleteModal';
        modal.className = 'bck-modal-backdrop';
        modal.innerHTML = `
          <div class="bck-modal-card" role="dialog" aria-modal="true" aria-labelledby="bckDelModalTitle">
            <h3 class="bck-modal-title" id="bckDelModalTitle">מחיקת שיחה</h3>
            <p class="bck-modal-desc" id="bckDelModalDesc"></p>
            <div class="bck-modal-btns">
              <button type="button" class="bck-modal-cancel" id="bckDelCancelBtn">ביטול</button>
              <button type="button" class="bck-modal-danger" id="bckDelConfirmBtn">מחק שיחה</button>
            </div>
          </div>
        `;
        document.body.appendChild(modal);
        modal.addEventListener('click', (ev) => {
          if (ev.target === modal) modal.classList.remove('open');
        });
      }
      const desc = modal.querySelector('#bckDelModalDesc');
      if (desc) desc.textContent = `האם אתה בטוח שברצונך למחוק את השיחה "${title || 'שיחה'}"?`;
      const cancelBtn = modal.querySelector('#bckDelCancelBtn');
      const confirmBtn = modal.querySelector('#bckDelConfirmBtn');
      cancelBtn.onclick = () => modal.classList.remove('open');
      confirmBtn.onclick = () => {
        modal.classList.remove('open');
        onConfirm();
      };
      modal.classList.add('open');
    }

    async function deleteCurrentSession(sessionIdOverride) {
      const sel = document.getElementById('chatSessionSelect');
      const sid = String(sessionIdOverride || (sel && sel.value) || getSessionId() || '').trim();
      if (!sid) {
        showToast('אין שיחה שמורה למחיקה');
        return;
      }
      const sessObj = cachedSessionsList.find(s => s.session_id === sid);
      const sessTitle = (sessObj && sessObj.title) ? sessObj.title : 'שיחה';
      showDeleteConfirmModal(sessTitle, async () => {
        if (pendingDelete && pendingDelete.sid !== sid) {
          await flushPendingDeleteNow();
        }
        const farmIdNow = opts.getFarmId();
        const timerId = setTimeout(async () => {
          if (!pendingDelete || pendingDelete.sid !== sid) return;
          const pd = pendingDelete;
          pendingDelete = null;
          try {
            await opts.fetchJson(`/api/farms/${encodeURIComponent(pd.farmId)}/chat/sessions/${encodeURIComponent(pd.sid)}`, {
              method: 'DELETE',
            });
          } catch (err) {
            showToast('שגיאה במחיקת שיחה: ' + (err && err.message ? err.message : err), 4000);
            refreshSessions(false);
          }
        }, 6000);
        pendingDelete = { sid, title: sessTitle, farmId: farmIdNow, timerId };

        if (getSessionId() === sid) {
          const next = cachedSessionsList.find(s => s.session_id !== sid);
          if (next) {
            isDraftNewSession = false;
            setSessionId(next.session_id);
            setManualPick(false);
            await loadSession(next.session_id);
          } else {
            startNewSession();
          }
        }
        renderSessionsDrawerList();
        syncDeleteSessionBtnState();
        showToast('השיחה נמחקה', 6000, {
          undoLabel: 'בטל (Undo)',
          onUndo: async () => {
            if (pendingDelete && pendingDelete.sid === sid) {
              clearTimeout(pendingDelete.timerId);
              pendingDelete = null;
            }
            isDraftNewSession = false;
            setSessionId(sid);
            await refreshSessions(false);
            await loadSession(sid);
            syncDeleteSessionBtnState();
            showToast('✓ המחיקה בוטלה');
          },
        });
      });
    }

    function ensureSessionDeleteButton() {
      const toolbar = document.querySelector('#aiDrawer .chat-toolbar');
      const sel = document.getElementById('chatSessionSelect');
      if (!toolbar || !sel) return;
      let btn = document.getElementById('bckDeleteSessionBtn');
      if (!btn) {
        btn = document.createElement('button');
        btn.type = 'button';
        btn.id = 'bckDeleteSessionBtn';
        btn.className = 'bck-del-sess-btn';
        btn.textContent = '🗑️';
        btn.title = 'מחק שיחה';
        btn.setAttribute('aria-label', 'מחק שיחה');
        btn.addEventListener('click', () => deleteCurrentSession());
      }
      toolbar.appendChild(btn);
      if (!document.getElementById('bckMoreToolsBtn')) {
        const mBtn = document.createElement('button');
        mBtn.type = 'button';
        mBtn.id = 'bckMoreToolsBtn';
        mBtn.className = 'bck-tools-toggle-btn';
        mBtn.textContent = '⚙️';
        mBtn.title = 'הגדרות שיחה וקול';
        mBtn.addEventListener('click', () => {
          const drawer = document.getElementById('aiDrawer');
          if (!drawer) return;
          const on = drawer.classList.toggle('bck-tools-open');
          mBtn.classList.toggle('active', on);
        });
        btn.insertAdjacentElement('beforebegin', mBtn);
      }
      syncDeleteSessionBtnState();
    }

    let windowControlsWired = false;
    function applyDrawerGeometry() {
      const drawer = document.getElementById('aiDrawer');
      if (!drawer || opts.standaloneWindow || drawer.dataset.standalone === '1') return;
      const backdrop = document.getElementById('drawerBackdrop');
      const isFloat = localStorage.getItem('bakai_chat_mode') === 'floating' && window.innerWidth >= 680;
      drawer.classList.add('bck-resizable');
      drawer.classList.toggle('bck-floating', isFloat);
      const floatBtn = document.getElementById('bckFloatToggleBtn');
      if (floatBtn) floatBtn.textContent = isFloat ? '📌 עגן בצד' : '🪟 חלון צף';
        if (isFloat) {
        let rect = null;
        try { rect = JSON.parse(localStorage.getItem('bakai_chat_float_rect') || 'null'); } catch (_) {}
        const w = Math.max(320, Math.min(window.innerWidth - 16, Number(rect && rect.w) || Math.min(720, Math.round(window.innerWidth * 0.62))));
        const h = Math.max(360, Math.min(window.innerHeight - 16, Number(rect && rect.h) || Math.min(760, Math.round(window.innerHeight * 0.84))));
        const l = Math.max(8, Math.min(window.innerWidth - w - 8, Number(rect && rect.l) || Math.round((window.innerWidth - w) / 2)));
        const t = Math.max(8, Math.min(window.innerHeight - h - 8, Number(rect && rect.t) || Math.round((window.innerHeight - h) / 2)));
        drawer.style.width = w + 'px';
        drawer.style.height = h + 'px';
        drawer.style.left = l + 'px';
        drawer.style.top = t + 'px';
        drawer.style.right = 'auto';
        if (backdrop && drawer.classList.contains('open')) backdrop.classList.remove('open');
      } else {
        const savedW = Number(localStorage.getItem('bakai_chat_drawer_width') || 0);
        drawer.style.top = '0';
        drawer.style.left = '0';
        drawer.style.right = 'auto';
        drawer.style.height = '100dvh';
        drawer.style.width = savedW >= 360 ? Math.min(window.innerWidth * 0.96, savedW) + 'px' : '';
      }
    }

    function ensureWindowControls() {
      const drawer = document.getElementById('aiDrawer');
      if (!drawer || opts.standaloneWindow || drawer.dataset.standalone === '1') return;
      injectCssOnce();
      if (!windowControlsWired) {
        windowControlsWired = true;
        const hdr = drawer.querySelector('.drawer-header');
        const btnGroup = hdr && hdr.lastElementChild;
        if (btnGroup) {
          if (!document.getElementById('bckPopoutWinBtn')) {
            const popBtn = document.createElement('button');
            popBtn.type = 'button';
            popBtn.id = 'bckPopoutWinBtn';
            popBtn.className = 'bck-win-btn';
            popBtn.title = 'פתח שיחה בחלון נפרד';
            popBtn.textContent = '↗️ חלון נפרד';
            popBtn.addEventListener('click', () => {
              const sid = getSessionId();
              const url = `/app/chat/?farm=${encodeURIComponent(opts.getFarmId())}${sid ? '&session=' + encodeURIComponent(sid) : ''}`;
              const w = Math.min(840, Math.max(540, Math.round(window.screen.availWidth * 0.48)));
              const h = Math.min(900, Math.max(620, Math.round(window.screen.availHeight * 0.86)));
              const win = window.open(url, `bakai_chat_${opts.getFarmId()}`, `width=${w},height=${h},resizable=yes,scrollbars=yes`);
              if (win) {
                win.focus();
                if (typeof global.closeDrawers === 'function') global.closeDrawers();
              } else {
                window.open(url, '_blank', 'noopener');
              }
            });
            btnGroup.insertBefore(popBtn, btnGroup.firstChild);
          }
          if (!document.getElementById('bckFloatToggleBtn')) {
            const flBtn = document.createElement('button');
            flBtn.type = 'button';
            flBtn.id = 'bckFloatToggleBtn';
            flBtn.className = 'bck-win-btn';
            flBtn.title = 'נתק לחלון צף ניתן להזזה ולשינוי גודל';
            flBtn.textContent = '🪟 חלון צף';
            flBtn.addEventListener('click', () => {
              const next = localStorage.getItem('bakai_chat_mode') === 'floating' ? 'docked' : 'floating';
              localStorage.setItem('bakai_chat_mode', next);
              applyDrawerGeometry();
            });
            btnGroup.insertBefore(flBtn, btnGroup.firstChild);
          }
        }
        function saveFloatOrDockedRect() {
          const r = drawer.getBoundingClientRect();
          if (drawer.classList.contains('bck-floating')) {
            localStorage.setItem('bakai_chat_float_rect', JSON.stringify({
              w: Math.round(r.width), h: Math.round(r.height), l: Math.round(r.left), t: Math.round(r.top),
            }));
          } else {
            localStorage.setItem('bakai_chat_drawer_width', String(Math.round(r.width)));
          }
        }
        function addResizeHandle(cls, title, axes) {
          if (drawer.querySelector('.' + cls)) return;
          const h = document.createElement('div');
          h.className = cls;
          h.title = title;
          drawer.appendChild(h);
          h.addEventListener('pointerdown', (e) => {
            e.preventDefault();
            e.stopPropagation();
            const isFloatNow = drawer.classList.contains('bck-floating');
            if (!isFloatNow && !axes.docked) return;
            const startX = e.clientX, startY = e.clientY;
            const r0 = drawer.getBoundingClientRect();
            const minW = 320, minH = 360;
            const onMove = (mv) => {
              const dx = mv.clientX - startX;
              const dy = mv.clientY - startY;
              if (axes.right) {
                const maxW = isFloatNow ? (window.innerWidth - r0.left - 8) : (window.innerWidth * 0.96);
                drawer.style.width = Math.max(minW, Math.min(maxW, r0.width + dx)) + 'px';
              }
              if (axes.left && isFloatNow) {
                const rightEdge = r0.left + r0.width;
                const nw = Math.max(minW, Math.min(rightEdge - 8, r0.width - dx));
                drawer.style.left = (rightEdge - nw) + 'px';
                drawer.style.width = nw + 'px';
              }
              if (axes.bottom && isFloatNow) {
                const maxH = window.innerHeight - r0.top - 8;
                drawer.style.height = Math.max(minH, Math.min(maxH, r0.height + dy)) + 'px';
              }
            };
            const onUp = () => {
              window.removeEventListener('pointermove', onMove);
              window.removeEventListener('pointerup', onUp);
              saveFloatOrDockedRect();
            };
            window.addEventListener('pointermove', onMove);
            window.addEventListener('pointerup', onUp);
          });
        }
        addResizeHandle('bck-resize-edge', 'גרור לשינוי רוחב', { right: true, docked: true });
        addResizeHandle('bck-resize-edge-l', 'גרור לשינוי רוחב (שמאל)', { left: true });
        addResizeHandle('bck-resize-edge-b', 'גרור לשינוי גובה', { bottom: true });
        addResizeHandle('bck-resize-corner', 'גרור לשינוי גודל חלון צף', { right: true, bottom: true });
        addResizeHandle('bck-resize-corner-bl', 'גרור לשינוי גודל חלון צף', { left: true, bottom: true });
        if (hdr) {
          hdr.addEventListener('pointerdown', (e) => {
            if (!drawer.classList.contains('bck-floating')) return;
            if (e.target && e.target.closest('button, a, select, input')) return;
            e.preventDefault();
            const startX = e.clientX, startY = e.clientY;
            const r0 = drawer.getBoundingClientRect();
            const onMove = (mv) => {
              const nl = Math.max(6, Math.min(window.innerWidth - r0.width - 6, r0.left + (mv.clientX - startX)));
              const nt = Math.max(6, Math.min(window.innerHeight - r0.height - 6, r0.top + (mv.clientY - startY)));
              drawer.style.left = nl + 'px';
              drawer.style.top = nt + 'px';
            };
            const onUp = () => {
              window.removeEventListener('pointermove', onMove);
              window.removeEventListener('pointerup', onUp);
              const r = drawer.getBoundingClientRect();
              localStorage.setItem('bakai_chat_float_rect', JSON.stringify({ w: Math.round(r.width), h: Math.round(r.height), l: Math.round(r.left), t: Math.round(r.top) }));
            };
            window.addEventListener('pointermove', onMove);
            window.addEventListener('pointerup', onUp);
          });
        }
      }
      applyDrawerGeometry();
    }

    let _providersLoaded = false;
    function getSelectedProvider() {
      if (!_canSelectModel) return '';
      const sel = document.getElementById('bckProviderSelect');
      const v = sel ? String(sel.value || '').trim() : (localStorage.getItem('bakai_chat_provider') || '');
      return v || '';
    }

    function getSelectedLang() {
      if (typeof global.getBakaiLang === 'function') return global.getBakaiLang();
      const raw = String(
        localStorage.getItem('bakai_lang') ||
        localStorage.getItem('bakai_app_lang') ||
        localStorage.getItem('bakai_ui_lang') ||
        localStorage.getItem('bakai_chat_lang') ||
        'he'
      ).trim().toLowerCase();
      return (raw === 'he' || raw === 'en' || raw === 'th' || raw === 'ml') ? raw : 'he';
    }

    function applyInputLangDirection(langPref) {
      const inp = document.getElementById('aiQuestion');
      if (!inp) return;
      const isLtr = (langPref === 'en' || langPref === 'th' || langPref === 'ml');
      inp.dir = isLtr ? 'ltr' : 'rtl';
      if (langPref === 'en') inp.placeholder = 'Ask BakAI...';
      else if (langPref === 'th') inp.placeholder = 'ถาม BakAI...';
      else if (langPref === 'ml') inp.placeholder = 'BakAI-യോട് ചോദിക്കുക...';
      else inp.placeholder = 'שאל את בקאי...';
    }

    let _langEventWired = false;
    function ensureLangPicker() {
      const oldSel = document.getElementById('bckLangSelect');
      if (oldSel) oldSel.remove();
      const curLang = getSelectedLang();
      applyInputLangDirection(curLang);
      const drawer = document.getElementById('aiDrawer');
      if (drawer && !opts.standaloneWindow && drawer.dataset.standalone !== '1') {
        const hdr = drawer.querySelector('.drawer-header');
        const host = document.getElementById('bakaiLangBarHost') || (hdr && hdr.lastElementChild);
        if (host && typeof global.mountBakaiLangBar === 'function') {
          global.mountBakaiLangBar(host, host.firstElementChild || null);
        }
      }
      if (!_langEventWired) {
        _langEventWired = true;
        global.addEventListener('bakai-lang-change', (ev) => {
          const l = (ev && ev.detail && ev.detail.lang) || getSelectedLang();
          applyInputLangDirection(l);
        });
      }
    }

    async function ensureProviderPicker() {
      ensureLangPicker();
      if (_providersLoaded) return;
      _providersLoaded = true;
      try {
        const res = await opts.fetchJson('/api/chat/providers');
        _canSelectModel = !!(res && res.can_select_model === true);
        const list = (res && Array.isArray(res.providers)) ? res.providers : [];
        const existingSel = document.getElementById('bckProviderSelect');
        if (!_canSelectModel || !list.length) {
          if (existingSel) existingSel.remove();
          return;
        }
        const toolbar = document.querySelector('#aiDrawer .chat-toolbar');
        if (!toolbar) return;
        let sel = existingSel;
        if (!sel) {
          sel = document.createElement('select');
          sel.id = 'bckProviderSelect';
          sel.title = 'בחירת מנוע/מודל AI לצ׳אט (מנהל-על בלבד)';
          sel.style.cssText = 'max-width:200px; font-size:12px; flex:0 0 auto;';
          sel.addEventListener('change', () => {
            localStorage.setItem('bakai_chat_provider', sel.value || '');
          });
          const delBtn = document.getElementById('bckDeleteSessionBtn');
          if (delBtn && delBtn.parentElement === toolbar) toolbar.insertBefore(sel, delBtn);
          else toolbar.appendChild(sel);
        }
        const activeFirst = list.find(p => p.configured);
        const autoLabel = activeFirst && activeFirst.default_model
          ? `🤖 אוטומטי (${activeFirst.default_model})`
          : '🤖 מודל: אוטומטי';
        const saved = localStorage.getItem('bakai_chat_provider') || '';
        const optsHtml = [`<option value="">${opts.esc(autoLabel)}</option>`];
        list.forEach((p) => {
          const id = opts.esc(p.id);
          const lbl = opts.esc(p.label || p.id);
          const mod = opts.esc(p.default_model || '');
          if (p.configured) {
            optsHtml.push(`<option value="${id}">${lbl} (${mod})</option>`);
          } else {
            optsHtml.push(`<option value="${id}" disabled>${lbl} (חסר מפתח API)</option>`);
          }
        });
        sel.innerHTML = optsHtml.join('');
        if (saved && list.some(p => p.id === saved && p.configured)) sel.value = saved;
        else sel.value = '';
      } catch (_) {
        _canSelectModel = false;
      }
    }

    async function ensureDrawerVersionPill() {
      const drawer = document.getElementById('aiDrawer');
      if (!drawer) return;
      const hdr = drawer.querySelector('.drawer-header') || document.querySelector('.topbar .brand');
      const titleBox = (hdr && hdr.querySelector('h1, h2')) || (hdr && hdr.firstElementChild) || drawer.querySelector('.chat-toolbar');
      if (!titleBox) return;
      let pill = document.getElementById('bckChatVersionPill');
      if (!pill) {
        pill = document.createElement('span');
        pill.id = 'bckChatVersionPill';
        pill.className = 'bakai-ver-pill';
        pill.dir = 'ltr';
        pill.style.cssText = 'display:inline-flex;align-items:center;margin-right:8px;vertical-align:middle;font-size:10.5px;font-weight:800;padding:2px 8px;border-radius:999px;background:#EFF4FA;color:#1B365D;border:1px solid #93B4D8;';
        titleBox.appendChild(pill);
      }
      if (global.__BAKAI_VERSION__ && global.__BAKAI_VERSION__.display) {
        pill.textContent = global.__BAKAI_VERSION__.display;
        pill.title = 'גרסת מערכת BakAI-II: ' + global.__BAKAI_VERSION__.display;
        return;
      }
      try {
        const res = await fetch('/api/version', { credentials: 'same-origin' });
        if (res.ok) {
          const d = await res.json();
          if (d && d.display) {
            global.__BAKAI_VERSION__ = d;
            pill.textContent = d.display;
            pill.title = 'גרסת מערכת BakAI-II: ' + d.display;
          }
        }
      } catch (_) {}
    }

    async function open() {
      ensureWindowControls();
      ensureDrawerVersionPill();
      ensureAttachMgr();
      ensureSessionDeleteButton();
      ensureProviderPicker();
      refreshFarmIdentityBar(true);
      await syncFromServer(true);
      preloadFarmDidYouKnow(opts.getFarmId(), opts.fetchJson);
      ensureSyncCtrl().start();
    }

    function close() {
      if (syncCtrl) syncCtrl.stop();
    }

    function renderRecoverableRetry(bDiv, bNum, messageText, retryQ, createdAt) {
      bDiv.className = 'msg bot';
      bDiv.dataset.recoverable = '1';
      const safeMsg = opts.esc(messageText || 'מצטער, העיבוד נקטע זמנית לפני שהושלם. נא לשלוח את השאלה שוב ואשמח להשיב מיד.');
      bDiv.innerHTML =
        buildMsgBadgeHtml(bNum, createdAt || new Date().toISOString()) +
        `<div>${safeMsg}</div>` +
        (retryQ ? `<div class="bck-retry-wrap"><button type="button" class="bck-retry-btn" data-act="retry" data-retry-q="${opts.esc(retryQ)}">🔄 שלח את השאלה שוב</button></div>` : '');
      wireActionButtons(bDiv);
    }

    function setSendBtnStopMode(active) {
      const btn = document.getElementById('aiSendBtn');
      if (!btn) return;
      if (active) {
        if (!btn.dataset.origLabel) btn.dataset.origLabel = btn.textContent || 'שלח';
        btn.disabled = false;
        btn.classList.add('bck-stop-mode');
        btn.textContent = '■';
        btn.title = 'עצור עיבוד';
        btn.setAttribute('aria-label', 'עצור עיבוד');
      } else {
        btn.classList.remove('bck-stop-mode');
        btn.textContent = btn.dataset.origLabel || 'שלח';
        btn.title = 'שלח';
        btn.setAttribute('aria-label', 'שלח');
        btn.disabled = false;
      }
    }

    function stop() {
      if (!isSending) return;
      userStoppedActive = true;
      if (activeAbortCtrl) {
        try { activeAbortCtrl.abort(); } catch (_) {}
      }
      showToast('⏹ העיבוד נעצר');
    }

    async function send(overrideQuestion) {
      if (isSending) {
        stop();
        return;
      }
      return sendWrapped(overrideQuestion);
    }

    async function _sendInner(overrideQuestion) {
      const input = document.getElementById('aiQuestion');
      const btn = document.getElementById('aiSendBtn');
      const box = document.getElementById('chatMessages');
      if (!input || !btn || !box || isSending) return;
      const mgr = ensureAttachMgr();
      const hasOverride = typeof overrideQuestion === 'string' && overrideQuestion.trim().length > 0;
      const atts = hasOverride ? [] : (mgr ? mgr.getPending() : []);
      const attsFull = hasOverride ? [] : (mgr ? mgr.getPendingFull() : []);
      let q = hasOverride ? overrideQuestion.trim() : input.value.trim();
      if (!q && !atts.length) return;
      if (!q && atts.length) q = 'נתח את התמונה / לכידת המסך המצורפת.';

      isSending = true;
      userStoppedActive = false;
      isDraftNewSession = false;
      global.__bakaiChatSending = true;
      setManualPick(false);
      if (!hasOverride) {
        input.value = '';
        input.style.height = 'auto';
        if (mgr) mgr.clear();
      }
      setSendBtnStopMode(true);

      if (loadedMsgCount === 0 && box.querySelectorAll('.msg').length <= 1 && !box.querySelector('[data-seq]')) {
        box.innerHTML = '';
      }
      const drawerEl = document.getElementById('aiDrawer');
      if (drawerEl) drawerEl.classList.add('bck-has-history');
      const nowIso = new Date().toISOString();
      const uNum = Math.max(totalMsgCount, loadedMsgCount) + 1;
      const uDiv = buildMsgEl('user', q, uNum, attsFull, 0, nowIso);
      box.appendChild(uDiv);

      const bNum = uNum + 1;
      const bDiv = document.createElement('div');
      bDiv.className = 'msg bot';
      bDiv.innerHTML = `${buildMsgBadgeHtml(bNum, nowIso)}<div class="bck-live-slot"></div>`;
      box.appendChild(bDiv);
      box.scrollTop = box.scrollHeight;

      const langPref = getSelectedLang();
      const effReqLang = detectChatLangFromText(q, langPref);
      let liveStatusText = effReqLang === 'en'
        ? 'Checking farm data...'
        : (effReqLang === 'th' ? 'กำลังตรวจสอบข้อมูลฟาร์ม...' : (effReqLang === 'ml' ? 'ഫാം ഡാറ്റ പരിശോധിക്കുന്നു...' : 'בודק נתונים ברפת...'));
      let statusStepCount = 1;
      let isStreamingChunks = false;
      const sendStartedAt = Date.now();
      const curFarmId = opts.getFarmId();
      let quipDeck = buildWaitingQuipDeck(q, curFarmId, langPref);
      let lastQuipIdx = -1;
      if (!Array.isArray(_dykFactsByFarm[curFarmId]) || !_dykFactsByFarm[curFarmId].length) {
        preloadFarmDidYouKnow(curFarmId, opts.fetchJson).then((facts) => {
          if (facts && facts.length && lastQuipIdx <= 0) {
            const firstKept = quipDeck[0];
            const firstTxt = firstKept && firstKept.text;
            const rebuilt = buildWaitingQuipDeck(q, curFarmId, langPref);
            quipDeck = firstKept ? [firstKept, ...rebuilt.filter(x => x.text !== firstTxt)] : rebuilt;
          }
        });
      }

      function cleanupWaitingVideo() {
        const oldVid = bDiv.querySelector('.bck-dyk-vid-wrap video');
        if (oldVid) {
          try { oldVid.pause(); oldVid.removeAttribute('src'); oldVid.load(); } catch (_) {}
        }
      }

      function renderLiveWorkingState() {
        const el = bDiv.querySelector('.bck-live-slot') || bDiv.querySelector('div:last-child');
        if (!el || bDiv.dataset.done || bDiv.dataset.recoverable || isStreamingChunks) return;
        const elapsedMs = Math.max(0, Date.now() - sendStartedAt);
        const sec = Math.max(1, Math.round(elapsedMs / 1000));
        const showQuip = elapsedMs >= QUIP_FIRST_DELAY_MS && quipDeck.length > 0;
        const qIdx = showQuip ? Math.min(quipDeck.length - 1, Math.floor((elapsedMs - QUIP_FIRST_DELAY_MS) / QUIP_ROTATE_MS)) : -1;
        const qItem = qIdx >= 0 ? quipDeck[qIdx] : null;
        const quipText = qItem ? String(qItem.text || '') : '';

        let card = el.querySelector('.bck-work-card');
        if (!card) {
          el.innerHTML =
            '<div class="bck-work-card">' +
              '<div class="bck-work-top">' +
                '<span class="bck-work-dot"></span>' +
                '<span class="bck-work-status"></span>' +
                '<span class="bck-work-meta"></span>' +
              '</div>' +
              '<div class="bck-work-bar"></div>' +
              '<div class="bck-work-quip" style="display:none;"></div>' +
            '</div>';
          card = el.querySelector('.bck-work-card');
        }
        const stEl = card.querySelector('.bck-work-status');
        const metaEl = card.querySelector('.bck-work-meta');
        const quipEl = card.querySelector('.bck-work-quip');
        if (stEl) stEl.textContent = liveStatusText;
        if (metaEl) metaEl.textContent = `${ statusStepCount > 1 ? 'שלב ' + statusStepCount + ' · ' : '' }${sec} שנ׳`;
        if (quipEl) {
          if (showQuip && quipText) {
            quipEl.style.display = 'block';
            if (qIdx !== lastQuipIdx) {
              lastQuipIdx = qIdx;
              rememberShownQuip(qItem);
              const isDyk = quipText.includes('הידעת?');
              quipEl.classList.toggle('is-dyk', isDyk);
              quipEl.textContent = quipText;
              quipEl.style.animation = 'none';
              void quipEl.offsetWidth;
              quipEl.style.animation = '';
              box.scrollTop = box.scrollHeight;
            }
          } else {
            quipEl.style.display = 'none';
          }
        }
      }
      renderLiveWorkingState();
      const waitTickId = setInterval(renderLiveWorkingState, 1000);

      const sleepMs = (ms) => new Promise((r) => setTimeout(r, ms));
      async function recoverSavedReply(sid, afterSeq) {
        if (!sid) return null;
        for (let attempt = 0; attempt < 10; attempt++) {
          if (attempt > 0) await sleepMs(2000);
          try {
            const sd = await opts.fetchJson(
              `/api/farms/${opts.getFarmId()}/chat/sessions/${encodeURIComponent(sid)}?days=0&limit=40&after_seq=${Number(afterSeq || 0)}`
            );
            const list = sd.messages || [];
            const uHit = [...list].reverse().find(m => m.role === 'user' && String(m.content || '').trim() === q);
            const uMinSeq = uHit ? Number(uHit.seq || 0) : Number(afterSeq || 0);
            const bHit = [...list].reverse().find(m => m.role === 'assistant' && Number(m.seq || 0) > uMinSeq);
            if (bHit && bHit.content) {
              return { userMsg: uHit || null, botMsg: bHit, totalCount: Number(sd.total_count || 0) };
            }
          } catch (_) {}
        }
        return null;
      }

      // Ensure a session exists before /chat/stream so even if mobile network drops mid-flight, recovery can fetch the saved reply
      let activeSid = getSessionId();
      if (!activeSid) {
        try {
          const created = await opts.fetchJson(`/api/farms/${opts.getFarmId()}/chat/sessions`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ title: q.slice(0, 60) || 'שיחה חדשה' }),
          });
          if (created && created.session && created.session.session_id) {
            activeSid = created.session.session_id;
            setSessionId(activeSid);
            loadedSessionId = activeSid;
            refreshSessions(false);
          }
        } catch (_) {}
      }
      const preSendMaxSeq = loadedMaxSeq;

      function applyFinalPayload(data) {
        if (data.session_id) {
          setSessionId(data.session_id);
          loadedSessionId = data.session_id;
        }
        if (data.user_seq) {
          uDiv.dataset.seq = String(data.user_seq);
          if (!loadedMinSeq) loadedMinSeq = Number(data.user_seq);
          loadedMaxSeq = Math.max(loadedMaxSeq, Number(data.user_seq));
        }
        if (data.user_created_at) {
          const uBadgeEl = uDiv.querySelector('.msg-num-badge');
          if (uBadgeEl) uBadgeEl.outerHTML = buildMsgBadgeHtml(uNum, data.user_created_at);
        }
        if (data.seq) {
          loadedMaxSeq = Math.max(loadedMaxSeq, Number(data.seq));
        }
        const ans = data.answer || 'מצטער, לא התקבלה תשובה. נא לשלוח את השאלה שוב.';
        bDiv.dataset.done = '1';
        setBotContent(bDiv, ans, bNum, data.seq, data.created_at || new Date().toISOString(), {
          provider: data.provider || '',
          model: data.model || '',
          verified: !!data.verified,
          suggestions: Array.isArray(data.suggestions) ? data.suggestions : [],
          lang: data.lang || '',
        });
        if (global.BakaiAgentVoice) global.BakaiAgentVoice.onBotReply(ans, bDiv);
        loadedMsgCount += 2;
        totalMsgCount = Number(data.message_count || Math.max(totalMsgCount + 2, loadedMsgCount));
        updateMemoryInfo(totalMsgCount);
        refreshSessions(false);
        if (typeof opts.onBotSuccess === 'function') {
          try { opts.onBotSuccess(data); } catch (_) {}
        }
      }

      const streamAbortCtrl = typeof AbortController !== 'undefined' ? new AbortController() : null;
      activeAbortCtrl = streamAbortCtrl;
      let streamIdleTimer = null;
      let streamMaxTimer = null;
      let lastStreamText = '';
      const resetStreamIdle = () => {
        if (!streamAbortCtrl) return;
        if (streamIdleTimer) clearTimeout(streamIdleTimer);
        streamIdleTimer = setTimeout(() => streamAbortCtrl.abort(), 45000);
      };
      if (streamAbortCtrl) {
        resetStreamIdle();
        streamMaxTimer = setTimeout(() => streamAbortCtrl.abort(), 160000);
      }
      let handled = false;
      const outAppCtx = pendingContinueContext && pendingContinueContext.excerpt
        ? { continued_from_reply: pendingContinueContext.excerpt }
        : undefined;
      pendingContinueContext = null;
      const reqBody = JSON.stringify({
        question: q,
        session_id: activeSid || null,
        attachments: atts,
        studio_mode: !!opts.studioMode,
        provider: getSelectedProvider() || null,
        app_context: outAppCtx,
        lang: getSelectedLang(),
      });

      try {
        // Primary path: live SSE streaming with intermediate tool progress + progressive text
        try {
          const sRes = await fetch(`/api/farms/${opts.getFarmId()}/chat/stream`, {
            method: 'POST',
            credentials: 'same-origin',
            signal: streamAbortCtrl ? streamAbortCtrl.signal : undefined,
            headers: opts.getAuthHeaders({ 'Content-Type': 'application/json', 'Accept': 'text/event-stream' }),
            body: reqBody,
          });
          if (sRes.status === 401) {
            opts.showLoginOverlay('הסשן פג תוקף, נא להתחבר מחדש.');
            handled = true;
            return;
          }
          if (sRes.ok && sRes.body && typeof sRes.body.getReader === 'function') {
            const reader = sRes.body.getReader();
            const decoder = new TextDecoder('utf-8');
            let buf = '';
            let streamText = '';
            let donePayload = null;
            while (true) {
              const { value, done } = await reader.read();
              if (done) break;
              resetStreamIdle();
              buf += decoder.decode(value, { stream: true });
              const frames = buf.split('\n\n');
              buf = frames.pop() || '';
              for (const frame of frames) {
                const line = frame.split('\n').find(l => l.startsWith('data:'));
                if (!line) continue;
                let ev = null;
                try { ev = JSON.parse(line.slice(5).trim()); } catch (_) { continue; }
                if (!ev || typeof ev !== 'object') continue;
                if (ev.type === 'session') {
                  if (ev.session_id) {
                    setSessionId(ev.session_id);
                    loadedSessionId = ev.session_id;
                  }
                  if (ev.user_seq) {
                    uDiv.dataset.seq = String(ev.user_seq);
                    if (!loadedMinSeq) loadedMinSeq = Number(ev.user_seq);
                    loadedMaxSeq = Math.max(loadedMaxSeq, Number(ev.user_seq));
                  }
                  if (ev.user_created_at) {
                    const uBadgeEl = uDiv.querySelector('.msg-num-badge');
                    if (uBadgeEl) uBadgeEl.outerHTML = buildMsgBadgeHtml(uNum, ev.user_created_at);
                  }
                } else if (ev.type === 'status' && ev.text && !isStreamingChunks) {
                  const nextStatus = String(ev.text);
                  if (nextStatus !== liveStatusText) {
                    statusStepCount += 1;
                    liveStatusText = nextStatus;
                  }
                  renderLiveWorkingState();
                } else if (ev.type === 'chunk' && ev.text) {
                  isStreamingChunks = true;
                  streamText += String(ev.text);
                  lastStreamText = streamText;
                  const cleanStream = streamText.replace(/<<<\s*SUGGESTIONS[\s\S]*$/i, '');
                  const el = bDiv.querySelector('div:last-child');
                  if (el && !bDiv.dataset.done) {
                    el.innerHTML = opts.renderBotMarkdown ? opts.renderBotMarkdown(cleanStream) : opts.esc(cleanStream);
                    box.scrollTop = box.scrollHeight;
                  }
                } else if (ev.type === 'done') {
                  donePayload = ev.payload || {};
                }
              }
            }
            if (donePayload) {
              if (!donePayload.recoverable) {
                applyFinalPayload(donePayload);
              } else {
                renderRecoverableRetry(bDiv, bNum, donePayload.answer, donePayload.retry_question || q, donePayload.created_at || new Date().toISOString());
                if (global.BakaiAgentVoice && global.BakaiAgentVoice.onBotError) global.BakaiAgentVoice.onBotError();
              }
              handled = true;
              return;
            }
          }
        } catch (_) {}

        if (userStoppedActive) {
          handled = true;
          bDiv.dataset.done = '1';
          const partial = lastStreamText.replace(/<<<\s*SUGGESTIONS[\s\S]*$/i, '').trim();
          const slot = bDiv.querySelector('.bck-live-slot') || bDiv.querySelector('div:last-child');
          if (slot) {
            if (partial) {
              slot.innerHTML = (opts.renderBotMarkdown ? opts.renderBotMarkdown(partial) : opts.esc(partial)) +
                '<div class="bck-stop-note">⏹ העיבוד נעצר לבקשתך.</div>';
            } else {
              slot.innerHTML = '<div class="bck-stop-note">⏹ העיבוד נעצר.</div>';
            }
          }
          return;
        }

        // Fallback path: fresh AbortController for synchronous JSON endpoint if streaming didn't complete
        if (!handled) {
          const askAbortCtrl = typeof AbortController !== 'undefined' ? new AbortController() : null;
          activeAbortCtrl = askAbortCtrl;
          const askTimer = askAbortCtrl ? setTimeout(() => askAbortCtrl.abort(), 75000) : null;
          try {
            const res = await fetch(`/api/farms/${opts.getFarmId()}/ask`, {
              method: 'POST',
              credentials: 'same-origin',
              signal: askAbortCtrl ? askAbortCtrl.signal : undefined,
              headers: opts.getAuthHeaders({ 'Content-Type': 'application/json' }),
              body: reqBody,
            });
            if (res.status === 401) {
              opts.showLoginOverlay('הסשן פג תוקף, נא להתחבר מחדש.');
              handled = true;
              return;
            }
            const data = await res.json().catch(() => ({}));
            if (res.ok && !data.recoverable) {
              applyFinalPayload(data);
              handled = true;
              return;
            }
            if (res.ok && data.recoverable) {
              renderRecoverableRetry(bDiv, bNum, data.answer, data.retry_question || q, data.created_at || new Date().toISOString());
              if (global.BakaiAgentVoice && global.BakaiAgentVoice.onBotError) global.BakaiAgentVoice.onBotError();
              handled = true;
              return;
            }
          } catch (_) {
          } finally {
            if (askTimer) clearTimeout(askTimer);
          }
        }

        if (!handled && userStoppedActive) {
          handled = true;
          bDiv.dataset.done = '1';
          const slot = bDiv.querySelector('.bck-live-slot') || bDiv.querySelector('div:last-child');
          if (slot) slot.innerHTML = '<div class="bck-stop-note">⏹ העיבוד נעצר.</div>';
        }
        if (!handled) {
          liveStatusText = 'בודק השלמת תשובה מהשרת...';
          renderLiveWorkingState();
          const rec = await recoverSavedReply(activeSid || getSessionId(), preSendMaxSeq);
          if (rec && rec.botMsg) {
            if (rec.userMsg && rec.userMsg.seq) {
              uDiv.dataset.seq = String(rec.userMsg.seq);
              if (!loadedMinSeq) loadedMinSeq = Number(rec.userMsg.seq);
              loadedMaxSeq = Math.max(loadedMaxSeq, Number(rec.userMsg.seq));
            }
            if (rec.userMsg && rec.userMsg.created_at) {
              const uBadgeEl = uDiv.querySelector('.msg-num-badge');
              if (uBadgeEl) uBadgeEl.outerHTML = buildMsgBadgeHtml(uNum, rec.userMsg.created_at);
            }
            const bSeq = Number(rec.botMsg.seq || 0);
            if (bSeq) loadedMaxSeq = Math.max(loadedMaxSeq, bSeq);
            const ans = String(rec.botMsg.content || '');
            bDiv.dataset.done = '1';
            setBotContent(bDiv, ans, bNum, bSeq, rec.botMsg.created_at || new Date().toISOString());
            if (global.BakaiAgentVoice) global.BakaiAgentVoice.onBotReply(ans, bDiv);
            loadedMsgCount += 2;
            totalMsgCount = Number(rec.totalCount || Math.max(totalMsgCount + 2, loadedMsgCount));
            updateMemoryInfo(totalMsgCount);
            refreshSessions(false);
          } else {
            renderRecoverableRetry(
              bDiv,
              bNum,
              'מצטער, החיבור או עיבוד התשובה נקטעו לפני שהסתיימו. אפשר לשלוח את השאלה שוב בלחיצה אחת.',
              q
            );
            if (global.BakaiAgentVoice && global.BakaiAgentVoice.onBotError) global.BakaiAgentVoice.onBotError();
          }
        }
      } finally {
        clearInterval(waitTickId);
        cleanupWaitingVideo();
        if (streamIdleTimer) clearTimeout(streamIdleTimer);
        if (streamMaxTimer) clearTimeout(streamMaxTimer);
        activeAbortCtrl = null;
        isSending = false;
        global.__bakaiChatSending = false;
        setSendBtnStopMode(false);
        box.scrollTop = box.scrollHeight;
      }
    }

    async function sendWrapped(overrideQuestion) {
      try {
        await _sendInner(overrideQuestion);
      } finally {
        activeAbortCtrl = null;
        isSending = false;
        global.__bakaiChatSending = false;
        setSendBtnStopMode(false);
      }
    }

    return {
      open,
      close,
      send,
      stop,
      refreshSessions,
      loadSession,
      switchSession,
      startNewSession,
      deleteSession: deleteCurrentSession,
      setBotContent,
      appendMessage: (role, content, atts) => {
        const box = document.getElementById('chatMessages');
        if (!box) return null;
        const el = buildMsgEl(role, content, ++loadedMsgCount, atts, 0);
        box.appendChild(el);
        box.scrollTop = box.scrollHeight;
        return el;
      },
      exportMessage: (idx, mode) => exportMessage(cache[idx] || '', mode),
      getSessionId,
      isSending: () => isSending,
    };
  }

  function formatInlineMarkdown(text, escFn) {
    const e = typeof escFn === 'function'
      ? escFn
      : (v) => String(v == null ? '' : v).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;').replace(/'/g, '&#39;');
    let s = e(text);
    const tokens = [];
    const stash = (html) => {
      const idx = tokens.length;
      tokens.push(html);
      return `\u0000BCKTOK${idx}\u0000`;
    };

    const cowBtnHtml = (tag, label) => {
      const cleanTag = String(tag || '').replace(/[^\d]/g, '');
      const lbl = label || `#${cleanTag}`;
      return `<button type="button" class="tag-link" dir="ltr" onclick="if(window.openCowCard){openCowCard('${cleanTag}');}else if(window.openBakAICowCard){openBakAICowCard('${cleanTag}');}else{window.open('/app/cowcard/?cow=${cleanTag}','_blank','noopener');}">${lbl}</button>`;
    };

    // 1. Markdown links [label](url) for /api/, /app/, or https:// (protect before cow-tag pass)
    s = s.replace(/\[([^\]]+)\]\(((?:\/api\/|\/app\/|https?:\/\/)[^)\s]+)\)/g, (_, lbl, url) => {
      const cowM = url.match(/\/app\/cowcard\/[^)]*(?:\?|&amp;|&)cow=(\d{2,6})\b/i);
      if (cowM) return stash(cowBtnHtml(cowM[1], lbl));
      return stash(`<a class="chat-report-link" href="${url}" target="_blank" rel="noopener">${lbl}</a>`);
    });

    // 2. Bare official URLs outside markdown links
    s = s.replace(/(^|[\s(])((?:https?:\/\/bakai-ii-cloud\.onrender\.com|\/api\/farms\/|\/app\/cowcard\/)[^\s)<]+)/g, (m, pre, url) => {
      const cowM = url.match(/\/app\/cowcard\/[^\s]*(?:\?|&amp;|&)cow=(\d{2,6})\b/i);
      if (cowM) return `${pre}${stash(cowBtnHtml(cowM[1]))}`;
      return `${pre}${stash(`<a class="chat-report-link" href="${url}" target="_blank" rel="noopener">${url}</a>`)}`;
    });

    // 3. Inline code and bold
    s = s.replace(/`([^`]+)`/g, (_, code) => stash(`<code>${code}</code>`));
    s = s.replace(/\*\*(.*?)\*\*/g, '<strong>$1</strong>');

    // 4. Cow tags (#1234) outside HTML entities like &#39; and stashed tokens
    s = s.replace(/(^|[^&])#(\d{2,6})\b/g, (_, pre, tag) => `${pre}${stash(cowBtnHtml(tag))}`);

    return s.replace(/\u0000BCKTOK(\d+)\u0000/g, (_, i) => tokens[Number(i)] || '');
  }

  // Mobile keyboard fix: track the visual viewport so the chat input stays visible above the on-screen keyboard
  function installKeyboardViewportFix() {
    if (global.__bckVvFix) return;
    global.__bckVvFix = true;
    const root = document.documentElement;
    const vv = global.visualViewport;
    function scrollChatToEnd() {
      const box = document.getElementById('chatMessages');
      if (box) box.scrollTop = box.scrollHeight;
    }
    function apply() {
      if (!vv) return;
      root.style.setProperty('--bck-vvh', Math.round(vv.height) + 'px');
      root.style.setProperty('--bck-vvt', Math.round(vv.offsetTop) + 'px');
      const ae = document.activeElement;
      if (ae && ae.id === 'aiQuestion') scrollChatToEnd();
    }
    if (vv) {
      vv.addEventListener('resize', apply);
      vv.addEventListener('scroll', apply);
      apply();
    }
    document.addEventListener('focusin', (e) => {
      const t = e.target;
      if (!t || t.id !== 'aiQuestion') return;
      [120, 350, 650].forEach((ms) => setTimeout(() => {
        apply();
        try { t.scrollIntoView({ block: 'nearest' }); } catch (_) {}
        scrollChatToEnd();
      }, ms));
    });
    document.addEventListener('focusout', (e) => {
      if (e.target && e.target.id === 'aiQuestion') setTimeout(apply, 250);
    });
  }
  installKeyboardViewportFix();

  global.BakaiChatKit = {
    isTouchMobile,
    copyText,
    shareWhatsApp,
    markdownToCleanText,
    markdownToWhatsapp,
    formatInlineMarkdown,
    renderMessageAttachmentsHtml,
    wireMessageImages,
    openLightbox,
    showToast,
    createAttachmentManager,
    createSyncController,
    createChatController,
  };
})(window);
