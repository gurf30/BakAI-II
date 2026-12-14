export const FARM_APPS = [
  {
    name: { he: "טיפולים והזרקות", en: "Treatments", th: "การรักษาและฉีดยา", ml: "ചികിത്സയും കുത്തിവയ്പ്പും" },
    icon: "syringe",
    url: "/app/treatments/",
    workerAllowed: true,
  },
  {
    name: { he: "ביקור וטרינר", en: "Vet Visit", th: "ตรวจสัตวแพทย์", ml: "വെറ്റ് സന്ദർശനം" },
    icon: "stethoscope",
    url: "/app/vet/",
    workerAllowed: true,
  },
  {
    name: { he: "מזריע (שטח)", en: "Inseminator", th: "ผสมเทียม", ml: "ബീജസങ്കലനം" },
    icon: "paw-print",
    url: "/app/insem/",
    workerAllowed: true,
  },
  {
    name: { he: "מערכת שידוכים", en: "Mating Engine", th: "ระบบจับคู่", ml: "മേറ്റിംഗ്" },
    icon: "dna",
    url: "/app/mating/",
    workerAllowed: false,
  },
  {
    name: { he: "כרטיס פרה רשמי", en: "Cow Card", th: "ข้อมูลโค", ml: "പശു കാർഡ്" },
    icon: "id-card",
    url: "/app/cowcard/",
    workerAllowed: true,
  },
  {
    name: { he: "פורטל בקאי-2 הראשי", en: "BakAI-II Portal", th: "พอร์ทัลหลัก BakAI-II", ml: "ബക്കായ്-2 പോർട്ടൽ" },
    icon: "layout-grid",
    url: "/",
    workerAllowed: false,
  },
  {
    name: { he: "מרכז ניהול (שולחני)", en: "Desktop Manager", th: "จัดการบนคอมพิวเตอร์", ml: "ഡെസ്ക്ടോപ്പ് മാനേജർ" },
    icon: "milk",
    url: "/app/treatments/manage",
    workerAllowed: false,
  },
  {
    name: { he: "טבלאות הזנה לנעה", en: "NOA Outbox", th: "ตารางป้อน NOA", ml: "NOA ഔട്ട്ബോക്സ്" },
    icon: "layout-grid",
    url: "/app/noa-outbox/",
    workerAllowed: false,
  },
];
