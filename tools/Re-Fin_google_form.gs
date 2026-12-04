/**
 * Re-Fin: สร้าง Google Form "แบบสอบถามผู้กู้ สำหรับวิเคราะห์รีไฟแนนซ์บ้าน" พร้อม Google Sheet เก็บคำตอบ
 *
 * วิธีใช้
 * 1. เปิด https://script.google.com ด้วยบัญชี Google ที่ต้องการให้เป็นเจ้าของฟอร์ม แล้วกด "โครงการใหม่"
 * 2. ลบโค้ดเดิมใน Code.gs วางโค้ดทั้งไฟล์นี้แทน
 * 3. แก้ค่า CONTACT ด้านล่างเป็นช่องทางติดต่อทีม (ใช้ในข้อความขอความยินยอม)
 * 4. เลือกฟังก์ชัน createReFinForm แล้วกด Run อนุญาตสิทธิ์ตามที่ Google ถาม (ครั้งแรกครั้งเดียว)
 * 5. เปิด "Execution log" จะเห็นลิงก์ 3 ลิงก์: ลิงก์ส่งให้ผู้กู้, ลิงก์แก้ไขฟอร์ม และลิงก์ Google Sheet ที่เก็บคำตอบ
 *
 * คำตอบในฟอร์มตรงกับช่องในหน้าจอหลักของโปรแกรม (gui_main.FIELDS) ทีละช่อง
 * นำเข้าโปรแกรม: Google Sheet > File > Download > CSV แล้วกด "Import ผู้กู้ (CSV)" ในโปรแกรม
 * (หรือ python main.py --import-borrowers responses.csv --analyze) ชื่อคำถามต้องตรงกับ app/borrower_import.py
 * ห้าม commit Google Sheet หรือไฟล์ที่ export จากคำตอบขึ้น GitHub เพราะเป็นข้อมูลส่วนบุคคล
 */

const CONTACT = 'ระบุช่องทางติดต่อทีม เช่น อีเมลกลุ่ม';   // แก้ก่อนกด Run

const BANKS = [
  'ธนาคารกรุงเทพ (BBL)', 'ธนาคารกสิกรไทย (KBANK)', 'ธนาคารกรุงไทย (KTB)', 'ธนาคารไทยพาณิชย์ (SCB)',
  'ธนาคารกรุงศรีอยุธยา (BAY)', 'ธนาคารทหารไทยธนชาต (TTB)', 'ธนาคารออมสิน (GSB)', 'ธนาคารอาคารสงเคราะห์ (GHB)',
  'ธนาคารเกียรตินาคินภัทร (KKP)', 'ธนาคารแลนด์แอนด์เฮ้าส์ (LHBANK)'
];

const NUMBER_HINT = 'พิมพ์ตัวเลขอย่างเดียว ไม่ต้องใส่จุลภาคหรือหน่วย';

function between_(min, max, text) {
  return FormApp.createTextValidation().setHelpText(text || `ตัวเลขระหว่าง ${min} ถึง ${max}`)
    .requireNumberBetween(min, max).build();
}
function above_(min, text) {
  return FormApp.createTextValidation().setHelpText(text || `ตัวเลขมากกว่า ${min}`)
    .requireNumberGreaterThan(min).build();
}
function atLeast_(min, text) {
  return FormApp.createTextValidation().setHelpText(text || `ตัวเลขตั้งแต่ ${min} ขึ้นไป`)
    .requireNumberGreaterThanOrEqualTo(min).build();
}
// จำนวนเต็มในช่วงที่กำหนด: requireNumberBetween รับทศนิยมด้วย (เช่น 36.5) แต่ระบบรับเฉพาะจำนวนเต็ม
const AGE_ONLY = /^\s*(1[89]|[2-9][0-9]|100)\s*$/.source;               // 18 ถึง 100
const CODE_ONLY = /^\s*[A-Za-z0-9-]{2,20}\s*$/.source;                    // รหัสผู้กู้ เช่น RF001
const MONTHS_ONLY = /^\s*([1-9][0-9]?|[1-5][0-9]{2}|600)\s*$/.source;    // 1 ถึง 600
function whole_(pattern, text) {
  return FormApp.createTextValidation().setHelpText(text).requireTextMatchesPattern(pattern).build();
}
function number_(form, title, help, validation, required) {
  return form.addTextItem().setTitle(title).setHelpText(help ? `${help} (${NUMBER_HINT})` : NUMBER_HINT)
    .setValidation(validation).setRequired(required);
}

function createReFinForm() {
  const form = FormApp.create('Re-Fin: แบบสอบถามผู้กู้ สำหรับวิเคราะห์รีไฟแนนซ์บ้าน');
  form.setDescription(
    'Re-Fin เป็นระบบช่วยตัดสินใจว่าควรอยู่สัญญาเดิม ขอลดดอกเบี้ยกับธนาคารเดิม (Retention) หรือรีไฟแนนซ์ไปธนาคารอื่น ' +
    'โดยเทียบต้นทุนจริงจากแพ็กเกจของ 10 ธนาคาร\n\n' +
    'ใช้เวลาประมาณ 5 นาที เตรียมใบแจ้งยอดสินเชื่อบ้านล่าสุดไว้ จะช่วยให้กรอกยอดหนี้ ดอกเบี้ย และระยะเวลาคงเหลือได้ตรง\n\n' +
    'แบบสอบถามนี้เป็นส่วนหนึ่งของโครงงานรายวิชา DADS 4002 สถาบันบัณฑิตพัฒนบริหารศาสตร์ (NIDA) ' +
    'ผลการวิเคราะห์เป็นการประมาณเพื่อช่วยตัดสินใจ ไม่ใช่คำแนะนำทางการเงิน และอนุมัติจริงขึ้นกับธนาคาร');
  form.setProgressBar(true);
  form.setCollectEmail(false);
  form.setAllowResponseEdits(false);
  form.setShowLinkToRespondAgain(false);
  form.setConfirmationMessage(
    'ขอบคุณที่ให้ข้อมูลครับ ทีม Re-Fin จะนำไปวิเคราะห์และแจ้งผลทางอีเมลที่ให้ไว้ (ถ้ามี)');

  // ---- หน้า 1: ความยินยอม ----
  const consent = form.addMultipleChoiceItem()
    .setTitle('ความยินยอมในการใช้ข้อมูล')
    .setHelpText(
      'ข้อมูลที่ท่านกรอกจะใช้เพื่อ (1) วิเคราะห์ทางเลือกรีไฟแนนซ์ให้ท่าน และ (2) วิเคราะห์ภาพรวมในโครงงานของรายวิชา ' +
      'ระบุตัวผู้ตอบด้วยรหัสผู้กู้ ไม่ใช้ชื่อจริง ข้อมูลจะเก็บในฐานข้อมูลของทีมเท่านั้น ไม่เผยแพร่เป็นรายบุคคล และไม่ขึ้นเว็บไซต์สาธารณะ ' +
      `ท่านขอดูหรือขอลบข้อมูลได้ทุกเมื่อที่: ${CONTACT}`)
    .setRequired(true);

  // ---- หน้า 2: ข้อมูลผู้กู้ ----
  const pBorrower = form.addPageBreakItem().setTitle('ข้อมูลผู้กู้');
  form.addTextItem().setTitle('รหัสผู้กู้')
    .setHelpText('ใส่รหัสที่ได้รับจากทีม Re-Fin เช่น RF001 ห้ามใช้ชื่อจริง ใช้อ้างอิงตอนแจ้งผลเท่านั้น')
    .setValidation(whole_(CODE_ONLY, 'รหัสเป็นตัวอักษรอังกฤษ ตัวเลข หรือขีด (-) ยาว 2 ถึง 20 ตัว'))
    .setRequired(true);
  number_(form, 'อายุ (ปี)', '', whole_(AGE_ONLY, 'อายุเป็นจำนวนเต็ม 18 ถึง 100 ปี'), true);
  number_(form, 'รายได้ต่อเดือน (บาท)', 'รายได้รวมก่อนหักภาษี', above_(0), true);
  number_(form, 'ภาระหนี้อื่นต่อเดือน (บาท)',
    'ค่างวดรถ บัตรเครดิต สินเชื่อส่วนบุคคล ฯลฯ ไม่รวมค่างวดบ้าน ถ้าไม่มีให้ใส่ 0', atLeast_(0), true);
  number_(form, 'ราคาประเมินบ้านหรือคอนโด (บาท)',
    'ใช้ราคาประเมินล่าสุดจากธนาคาร ถ้าไม่ทราบใช้ราคาตลาดโดยประมาณ ซึ่งมักสูงกว่าราคาประเมิน ผลจึงอาจดีกว่าความจริง',
    above_(0), true);
  number_(form, 'ค่างวดสูงสุดที่ผ่อนไหวต่อเดือน (บาท)', 'ไม่บังคับ', above_(0), false);
  number_(form, 'ตั้งใจจะถือสัญญาใหม่นานกี่เดือน',
    'เช่น 36 ถ้าตั้งใจรีไฟแนนซ์อีกครั้งหลังหมดโปรโมชั่น 3 ปี', whole_(MONTHS_ONLY, 'จำนวนเดือนเป็นจำนวนเต็ม 1 ถึง 600'), true);

  // ---- หน้า 3: สัญญาบ้านปัจจุบัน ----
  form.addPageBreakItem().setTitle('สัญญาสินเชื่อบ้านปัจจุบัน')
    .setHelpText('ดูตัวเลขได้จากใบแจ้งยอดหรือแอปของธนาคาร');
  form.addListItem().setTitle('ธนาคารปัจจุบัน')
    .setHelpText('ระบบรองรับ 10 ธนาคารนี้ ถ้าสินเชื่อบ้านอยู่กับธนาคารอื่น ระบบยังวิเคราะห์ให้ไม่ได้')
    .setChoiceValues(BANKS).setRequired(true);
  number_(form, 'ยอดหนี้บ้านคงเหลือ (บาท)', '', above_(0), true);
  number_(form, 'ดอกเบี้ยบ้านปัจจุบัน (% ต่อปี)', 'เช่น 4.5', between_(0, 30, 'ร้อยละ 0 ถึง 30'), true);
  number_(form, 'ระยะเวลาผ่อนบ้านคงเหลือ (เดือน)', 'เช่น เหลือ 19 ปี = 228 เดือน',
    whole_(MONTHS_ONLY, 'จำนวนเดือนเป็นจำนวนเต็ม 1 ถึง 600'), true);
  number_(form, 'ต้องการผ่อนสัญญาใหม่นานกี่เดือน',
    'ไม่บังคับ เว้นว่างถ้าต้องการผ่อนเท่าระยะที่เหลือ เช่น 240 = 20 ปี ระยะยาวขึ้นค่างวดลดลงแต่ดอกเบี้ยรวมสูงขึ้น ' +
    'และธนาคารจำกัดอายุผู้กู้เมื่อครบสัญญา (ส่วนใหญ่ 65 ถึง 70 ปี)',
    whole_(MONTHS_ONLY, 'จำนวนเดือนเป็นจำนวนเต็ม 1 ถึง 600'), false);
  form.addMultipleChoiceItem()
    .setTitle('ยินดีทำประกันคุ้มครองสินเชื่อ (MRTA) กับสัญญาใหม่หรือไม่')
    .setHelpText('บางแพ็กเกจบังคับทำ MRTA ถ้าตอบ "ไม่ทำ" ระบบจะไม่แสดงแพ็กเกจเหล่านั้น')
    .setChoiceValues(['ยินดีทำ', 'ไม่ทำ', 'ยังไม่แน่ใจ']).setRequired(true);
  const hasMulti = form.addMultipleChoiceItem()
    .setTitle('มีสินเชื่ออเนกประสงค์ (Home for Cash) ที่ใช้บ้านหลังเดียวกันค้ำประกันหรือไม่')
    .setRequired(true);

  // ---- หน้า 4: สินเชื่ออเนกประสงค์ ----
  const pMulti = form.addPageBreakItem().setTitle('สินเชื่ออเนกประสงค์');
  number_(form, 'ยอดหนี้อเนกประสงค์คงเหลือ (บาท)', '', above_(0), true);
  number_(form, 'ดอกเบี้ยอเนกประสงค์ปัจจุบัน (% ต่อปี)', '', between_(0, 30, 'ร้อยละ 0 ถึง 30'), true);
  number_(form, 'ระยะเวลาผ่อนอเนกประสงค์คงเหลือ (เดือน)', '', whole_(MONTHS_ONLY, 'จำนวนเดือนเป็นจำนวนเต็ม 1 ถึง 600'), true);

  // ---- หน้า 5: ถามเรื่อง Retention ----
  const pRetAsk = form.addPageBreakItem().setTitle('ข้อเสนอจากธนาคารเดิม (Retention)');
  const hasRet = form.addMultipleChoiceItem()
    .setTitle('ธนาคารเดิมเสนอลดดอกเบี้ยให้ (Retention) แล้วหรือไม่')
    .setHelpText('ถ้ายังไม่ได้ขอ ตอบ "ยังไม่มี" ได้ ระบบจะเทียบเฉพาะสัญญาเดิมกับการรีไฟแนนซ์')
    .setRequired(true);

  // ---- หน้า 6: รายละเอียด Retention ----
  const pRet = form.addPageBreakItem().setTitle('รายละเอียดข้อเสนอ Retention');
  number_(form, 'ดอกเบี้ยบ้านที่ธนาคารเดิมเสนอ (% ต่อปี)', 'ถ้าเสนอหลายปี ใส่อัตราเฉลี่ย 3 ปีแรก',
    between_(0, 30, 'ร้อยละ 0 ถึง 30'), true);
  number_(form, 'ดอกเบี้ยอเนกประสงค์ที่ธนาคารเดิมเสนอ (% ต่อปี)', 'ไม่บังคับ เว้นว่างถ้าไม่มีหนี้อเนกประสงค์',
    between_(0, 30, 'ร้อยละ 0 ถึง 30'), false);
  number_(form, 'ระยะเวลาผ่อนหลังรับข้อเสนอ (เดือน)', 'ไม่บังคับ เว้นว่างถ้าเท่าเดิม',
    whole_(MONTHS_ONLY, 'จำนวนเดือนเป็นจำนวนเต็ม 1 ถึง 600'), false);
  number_(form, 'ค่าธรรมเนียมที่ต้องจ่าย (บาท)', 'ถ้าไม่มีให้ใส่ 0', atLeast_(0), true);
  number_(form, 'เงินคืนหรือส่วนลดที่ได้รับ (cashback, บาท)', 'ถ้าไม่มีให้ใส่ 0', atLeast_(0), true);

  // ---- หน้า 7: ช่องทางรับผล ----
  const pEnd = form.addPageBreakItem().setTitle('รับผลการวิเคราะห์');
  form.addTextItem().setTitle('อีเมลสำหรับรับผล')
    .setHelpText('ไม่บังคับ ถ้าไม่ต้องการรับผลให้เว้นว่าง')
    .setValidation(FormApp.createTextValidation().setHelpText('รูปแบบอีเมลไม่ถูกต้อง').requireTextIsEmail().build())
    .setRequired(false);
  form.addParagraphTextItem().setTitle('ข้อมูลเพิ่มเติม')
    .setHelpText('ไม่บังคับ เช่น กำลังจะครบ 3 ปี, ต้องการลดค่างวด, มีเงินก้อนจะโปะ').setRequired(false);

  // ---- ทางแยก: ต้องสร้างหน้าทั้งหมดก่อนจึงกำหนดได้ ----
  consent.setChoices([
    consent.createChoice('ยินยอม', pBorrower),
    consent.createChoice('ไม่ยินยอม (จบแบบสอบถาม)', FormApp.PageNavigationType.SUBMIT)]);
  hasMulti.setChoices([
    hasMulti.createChoice('มี', pMulti),
    hasMulti.createChoice('ไม่มี', pRetAsk)]);
  hasRet.setChoices([
    hasRet.createChoice('มี', pRet),
    hasRet.createChoice('ยังไม่มี', pEnd)]);

  // ---- Google Sheet เก็บคำตอบ ----
  const sheet = SpreadsheetApp.create('Re-Fin: คำตอบแบบสอบถามผู้กู้ (ข้อมูลส่วนบุคคล ห้ามเผยแพร่)');
  form.setDestination(FormApp.DestinationType.SPREADSHEET, sheet.getId());

  Logger.log('ลิงก์ส่งให้ผู้กู้: ' + form.getPublishedUrl());
  Logger.log('ลิงก์แก้ไขฟอร์ม: ' + form.getEditUrl());
  Logger.log('Google Sheet คำตอบ: ' + sheet.getUrl());
}
