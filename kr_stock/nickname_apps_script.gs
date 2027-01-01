/** @OnlyCurrentDoc */
/**
 * 매매기록 페이지 계정(아이디 + 비밀번호, 화면에는 닉네임)·접속 기록 (운영자 전용 구글 시트)
 *
 * 설치: 구글 시트 → 확장 프로그램 → Apps Script → 이 코드 전체 붙여넣기 → 저장
 *       → 배포 → 새 배포 → 유형 '웹 앱' → 실행: 나, 액세스 권한: 모든 사용자 → 배포
 *       → 웹 앱 주소(https://script.google.com/macros/s/…/exec)를 page.html 의 NICK_API 에 넣는다.
 * 코드를 바꾼 뒤에는: 배포 → 배포 관리 → 연필(수정) → 버전 '새 버전' → 배포 (주소는 그대로 유지)
 *
 * 시트(자동 생성)
 *  - accounts: 계정 ID, 아이디, 닉네임, 비밀번호(암호화된 값), 가입일, 마지막 접속, 접속 횟수, 마지막 기기, 이메일, 운영자, 상태, 개인정보 동의(동의 시각), 응원 AI
 *  - sessions: 로그인 토큰, 계정 ID, 기기 ID, 로그인 시각
 *  - visits  : 접속 시각, 닉네임, 기기 ID, 앱 설치, 기기
 * 운영자 관리
 *  - 닉네임 바꾸기: accounts 의 닉네임 칸을 고친다(로그인한 기기에도 다음 접속 때 반영).
 *  - 계정 지우기: accounts 에서 그 줄을 지운다(모든 기기에서 로그아웃).
 *  - 비밀번호 초기화: 비밀번호 칸을 비운다(다음 로그인 때 입력한 비밀번호가 새 비밀번호가 된다).
 * 운영자 지정: accounts 의 '운영자' 칸에 Y 를 넣는다(5분 안에 반영). 운영자는 페이지에서
 *  - 닉네임 옆에 '운영자' 표식이 붙고, 채팅 메시지를 지우고, 회원 목록을 보고 채팅 금지·이용 차단을 걸거나 풀 수 있다.
 *  - '상태' 칸: 비어 있음(정상) / 채팅금지(읽기만 가능) / 차단(로그인 불가, 모든 기기에서 로그아웃). 시트에서 직접 고쳐도 된다.
 * 아이디·비밀번호 저장: 비밀번호 대신 기기별 '저장 로그인 키'(sessions 시트의 r_ 로 시작하는 토큰)를 기기에 둔다.
 *  - 로그아웃해도 남고, 비밀번호 찾기로 비밀번호를 바꾸면 모두 지워진다. 운영자가 그 줄을 지워도 무효가 된다.
 * 비밀번호 찾기: 등록한 이메일로 6자리 인증번호(10분 유효)를 보낸다. 같은 아이디는 10분에 1번, 하루 3번까지.
 *  - 메일은 이 스크립트를 배포한 구글 계정의 Gmail 로 나간다(개인 계정은 하루 100통 한도).
 *  - 이 기능 때문에 처음 배포·새 버전 배포 때 '메일 보내기' 권한을 허용해야 한다.
 * 채팅(전체·1:1): chat 시트에 모든 메시지를 남기고, 최근 메시지·접속 여부는 캐시로 빠르게 주고받는다.
 *  - chat: 시각, 보낸 사람 ID, 보낸 닉네임, 받는 사람 ID(비어 있으면 전체 채팅), 받는 닉네임, 내용, 메시지 ID
 *  - 메시지 지우기: chat 시트에서 그 줄을 지운다(5분 안에 모든 화면에서 사라진다).
 *  - 접속: 웹·앱을 열어 둔 사람은 '접속 중'으로 표시된다(닫으면 약 1분 뒤 미접속).
 * 가상 투자 리그(league 시트): 매달 1천만원으로 시작해 장중(정규장)에만 사고판다. 가격은 네이버 시세를 서버가 직접 읽는다.
 *  - league: 시각, 계정 ID, 닉네임, 월, 종목코드, 종목명, 구분(매수/매도/손절/예약매도), 수량, 가격, 금액(매수 수수료 0.015%, 매도 수수료+세금 0.195% 반영)
 *  - league_stop: 계정 ID, 월, 종목코드, 손절가, 설정 시각, 예약매도가 (보유 종목 자동 매도 설정. 정규장 중 현재가가 손절가 이하이거나 예약매도가 이상이면 먼저 닿은 쪽으로 전량 매도)
 *  - 지난달 1위는 이번 달 내내 닉네임 옆에 🏆 가 붙는다. 이 기능 때문에 새 버전 배포 때 '외부 서비스 연결' 권한을 허용해야 한다.
 * 응원 AI: 회원이 응원하는 AI 분석가(chart·flow·news·value·risk)를 accounts '응원 AI' 칸에 둔다.
 * 회원 탈퇴: 본인이 비밀번호를 확인하면 계정·로그인 기록·보낸 채팅과 1:1 대화가 지워지고, 접속 기록의 닉네임은 '탈퇴 회원'으로 바뀐다.
 * 보관 기간: 채팅은 90일, 접속 기록(visits)은 1년이 지나면 하루 한 번 자동으로 지운다.
 * 비밀번호는 계정마다 다른 값을 섞어 암호화(SHA-256)해 저장하므로 운영자도 원래 비밀번호를 볼 수 없다.
 */
const NICK_RE = /^[가-힣a-zA-Z0-9_]{2,12}$/;
const LOGIN_RE = /^[a-zA-Z0-9_]{4,20}$/;
const MAX_FAIL = 5;          // 비밀번호 연속 오류 허용 횟수
const LOCK_SEC = 600;        // 초과 시 잠금 시간(초)
const MAIL_RE = /^[^\s@]{1,64}@[^\s@]+\.[^\s@]{2,}$/;
const CODE_SEC = 600;        // 인증번호 유효 시간(초)이자 다시 받기까지 기다리는 시간
const CODE_DAY = 3;          // 같은 아이디가 하루에 받을 수 있는 인증 메일 수
const MAIL_NAME = "국내주식 시그널";
const ACC_HEAD = ["계정 ID", "아이디", "닉네임", "비밀번호(암호화)", "가입일", "마지막 접속", "접속 횟수", "마지막 기기", "이메일", "운영자", "상태", "개인정보 동의", "응원 AI"];
const AIS = ["chart", "flow", "news", "value", "risk"];
const LEAGUE_CASH = 10000000, BUY_FEE = 0.00015, SELL_FEE = 0.00195;
const CHAT_DAYS = 90;        // 채팅 보관 기간(일)
const VISIT_DAYS = 365;      // 접속 기록 보관 기간(일)
const isAdm_ = v => /^(y|yes|o|v|운영자|✔|✓|true)$/i.test(String(v).trim());
const stOf_ = v => { const t = String(v).replace(/\s/g, ""); return t === "차단" ? "차단" : t === "채팅금지" ? "채팅금지" : ""; };

function sheet_(name, header) {
  const ss = SpreadsheetApp.getActiveSpreadsheet();
  let sh = ss.getSheetByName(name);
  if (!sh) { sh = ss.insertSheet(name); sh.appendRow(header); sh.setFrozenRows(1); }
  return sh;
}
function out_(obj) {
  return ContentService.createTextOutput(JSON.stringify(obj)).setMimeType(ContentService.MimeType.JSON);
}
function hash_(salt, pw) {
  const b = Utilities.computeDigest(Utilities.DigestAlgorithm.SHA_256, salt + "|" + pw, Utilities.Charset.UTF_8);
  return salt + ":" + b.map(x => ((x + 256) % 256).toString(16).padStart(2, "0")).join("");
}
function rand_(n) {
  return (Utilities.getUuid() + Utilities.getUuid()).replace(/-/g, "").slice(0, n);
}

function mask_(m) {
  const [a, d] = String(m).split("@");
  return a.slice(0, 2) + "*".repeat(Math.max(2, a.length - 2)) + "@" + d;
}
function today_() {
  return Utilities.formatDate(new Date(), "Asia/Seoul", "yyyyMMdd");
}
// 아이디별 하루 인증 메일 수(지난 날짜 기록은 지운다)
function mailCount_(accId, add) {
  const props = PropertiesService.getScriptProperties();
  const key = "mail_" + today_() + "_" + accId;
  const n = Number(props.getProperty(key) || 0);
  if (add) {
    const all = props.getProperties();
    Object.keys(all).forEach(k => { if (k.startsWith("mail_") && !k.startsWith("mail_" + today_())) props.deleteProperty(k); });
    props.setProperty(key, String(n + 1));
  }
  return n;
}

// ───────── 채팅 ─────────
const CHAT_KEEP = 60;        // 캐시에 두는 대화방별 최근 메시지 수
const CHAT_TTL = 300;        // 캐시 유지 시간(초). 시트에서 지운 메시지는 이 시간 안에 사라진다
const ON_SEC = 50;           // 마지막 확인 뒤 이 시간(초)까지 '접속 중'
const MSG_MAX = 300;         // 메시지 최대 글자 수
const chatSheet_ = () => sheet_("chat", ["시각", "보낸 사람 ID", "보낸 닉네임", "받는 사람 ID", "받는 닉네임", "내용", "메시지 ID"]);
const roomKey_ = (a, b) => b ? "c_dm_" + [a, b].sort().join("_") : "c_all";
const row2msg_ = r => ({ i: String(r[6]), t: new Date(r[0]).getTime(), f: String(r[1]), n: String(r[2]), x: String(r[5]) });

// 로그인 토큰 → 계정 {id, nick} (캐시 10분)
function who_(cache, token) {
  if (!token) return null;
  let accId = cache.get("tok_" + token);
  if (!accId) {
    const s = sheet_("sessions", ["로그인 토큰", "계정 ID", "기기 ID", "로그인 시각"]).getDataRange().getValues();
    const row = s.find((r, k) => k > 0 && r[0] === token);
    if (!row) return null;
    accId = String(row[1]);
    cache.put("tok_" + token, accId, 600);
  }
  const u = accounts_(cache).find(a => a.id === accId) || accounts_(cache, true).find(a => a.id === accId);
  if (!u || u.st === "차단") return null;
  return u;
}
// 전체 계정 목록 [{id, nick}] (캐시 5분)
function accounts_(cache, fresh) {
  const hit = !fresh && cache.get("accs");
  if (hit) return JSON.parse(hit);
  const rows = SpreadsheetApp.getActiveSpreadsheet().getSheetByName("accounts").getDataRange().getValues();
  const list = rows.slice(1).filter(r => r[0]).map(r => ({ id: String(r[0]), nick: String(r[2]), adm: isAdm_(r[9]), st: stOf_(r[10]), ai: String(r[12] || "") }));
  cache.put("accs", JSON.stringify(list), CHAT_TTL);
  return list;
}
// 캐시 값 {b: 만든 시각, v: 값}. 만든 지 CHAT_TTL 이 지나면 시트에서 다시 만든다(시트에서 지운 메시지 반영).
// 다시 만들 때는 메시지 보내기와 겹치지 않도록 잠근다(locked: 이미 잠근 상태).
function cached_(cache, key, build, locked) {
  const read = () => { const h = JSON.parse(cache.get(key) || "null"); return h && Date.now() - h.b < CHAT_TTL * 1000 ? h : null; };
  let h = read();
  if (h) return h.v;
  const lock = locked ? null : LockService.getScriptLock();
  if (lock) lock.waitLock(10000);
  try {
    h = read();
    if (h) return h.v;
    const v = build(chatSheet_().getDataRange().getValues().slice(1));
    cache.put(key, JSON.stringify({ b: Date.now(), v: v }), CHAT_TTL * 2);
    return v;
  } finally {
    if (lock) lock.releaseLock();
  }
}
function save_(cache, key, v) {   // 만든 시각은 그대로 두고 값만 바꾼다(잠근 상태에서만)
  const h = JSON.parse(cache.get(key) || "null");
  cache.put(key, JSON.stringify({ b: h ? h.b : Date.now(), v: v }), CHAT_TTL * 2);
}
// 대화방 최근 메시지
function room_(cache, a, b, locked) {
  return cached_(cache, roomKey_(a, b), rows => rows
    .filter(r => b ? (String(r[3]) && [String(r[1]), String(r[3])].sort().join() === [a, b].sort().join()) : !String(r[3]))
    .slice(-CHAT_KEEP).map(row2msg_), locked);
}
// 나에게 온 1:1 대화: {상대 ID: 마지막 메시지 시각}
function inbox_(cache, me, locked) {
  return cached_(cache, "c_in_" + me, rows => {
    const box = {};
    rows.forEach(r => { if (String(r[3]) === me) box[String(r[1])] = Math.max(box[String(r[1])] || 0, new Date(r[0]).getTime()); });
    return box;
  }, locked);
}

function chat_(req) {
  const cache = CacheService.getScriptCache();
  const me = who_(cache, req.token);
  if (!me) return { ok: false, reason: "expired" };
  cache.put("on_" + me.id, "1", ON_SEC);
  const peer = String(req.peer || "");

  if (req.action === "chat_send") {
    const text = String(req.text || "").replace(/\s+$/, "").slice(0, MSG_MAX);
    if (!text.trim()) return { ok: false, reason: "empty" };
    if (me.st === "채팅금지") return { ok: false, reason: "muted" };
    if (cache.get("rl_" + me.id)) return { ok: false, reason: "slow" };
    cache.put("rl_" + me.id, "1", 1);
    const to = peer ? accounts_(cache).find(a => a.id === peer) : null;
    if (peer && !to) return { ok: false, reason: "no_user" };
    if (peer === me.id) return { ok: false, reason: "no_user" };
    const lock = LockService.getScriptLock();
    lock.waitLock(10000);
    try {
      const now = new Date();
      const msg = { i: now.getTime().toString(36) + rand_(4), t: now.getTime(), f: me.id, n: me.nick, x: text };
      chatSheet_().appendRow([now, me.id, me.nick, to ? to.id : "", to ? to.nick : "", text, msg.i]);
      const list = room_(cache, me.id, peer, true).filter(m => m.i !== msg.i).concat([msg]).slice(-CHAT_KEEP);
      save_(cache, roomKey_(me.id, peer), list);
      if (to) {
        const box = inbox_(cache, to.id, true);
        box[me.id] = msg.t;
        save_(cache, "c_in_" + to.id, box);
      }
      return { ok: true, msg: msg };
    } finally {
      lock.releaseLock();
    }
  }

  // 운영자: 메시지 지우기
  if (req.action === "chat_del") {
    if (!me.adm) return { ok: false, reason: "no_admin" };
    const lock = LockService.getScriptLock();
    lock.waitLock(10000);
    try {
      const sh = chatSheet_(), rows = sh.getDataRange().getValues();
      const k = rows.findIndex((r, i) => i > 0 && String(r[6]) === String(req.msg));
      if (k < 0) return { ok: true };
      const from = String(rows[k][1]), to = String(rows[k][3]);
      sh.deleteRow(k + 1);
      const del = JSON.parse(cache.get("c_del") || "[]").concat([String(req.msg)]).slice(-200);
      cache.put("c_del", JSON.stringify(del), 21600);
      cache.remove(roomKey_(from, to));   // 다음 확인 때 시트에서 다시 만든다
      if (to) cache.remove("c_in_" + to);
      return { ok: true };
    } finally {
      lock.releaseLock();
    }
  }

  // chat_poll: 접속 표시 + 참여자 목록 + 새 메시지
  const users = accounts_(cache);
  const on = cache.getAll(users.map(u => "on_" + u.id));
  const out = {
    ok: true, me: me,
    users: (champ => users.filter(u => u.st !== "차단").map(u => ({ id: u.id, nick: u.nick, on: !!on["on_" + u.id], adm: u.adm, champ: u.id === champ })))(champId_()),
    del: JSON.parse(cache.get("c_del") || "[]"),
    inbox: inbox_(cache, me.id),
  };
  const all = room_(cache, "", "");
  out.allLast = all.length ? all[all.length - 1].t : 0;
  out.allFrom = all.length ? all[all.length - 1].f : "";
  if (req.room === "all") out.msgs = all.filter(m => m.t >= Number(req.since || 0));
  else if (req.room === "dm" && peer) out.msgs = room_(cache, me.id, peer).filter(m => m.t >= Number(req.since || 0));
  if (out.msgs && !req.since) out.full = true;   // 처음 열 때는 최근 메시지 전체
  return out;
}

// ───────── 운영자 ─────────
function admin_(req) {
  const cache = CacheService.getScriptCache();
  const me = who_(cache, req.token);
  if (!me || !me.adm) return { ok: false, reason: "no_admin" };
  const acc = sheet_("accounts", ACC_HEAD);
  const rows = acc.getDataRange().getValues();
  if (req.op === "status") {
    const st = stOf_(req.st);
    const k = rows.findIndex((r, i) => i > 0 && String(r[0]) === String(req.target));
    if (k < 0) return { ok: false, reason: "no_user" };
    if (isAdm_(rows[k][9])) return { ok: false, reason: "is_admin" };
    const lock = LockService.getScriptLock();
    lock.waitLock(10000);
    try {
      acc.getRange(k + 1, 11).setValue(st);
      if (st === "차단") {   // 모든 기기에서 로그아웃(저장 로그인 키 포함)
        const ses = sheet_("sessions", ["로그인 토큰", "계정 ID", "기기 ID", "로그인 시각"]);
        const s = ses.getDataRange().getValues();
        for (let i = s.length - 1; i >= 1; i--) if (String(s[i][1]) === String(req.target)) { cache.remove("tok_" + s[i][0]); ses.deleteRow(i + 1); }
      }
    } finally {
      lock.releaseLock();
    }
    cache.remove("accs");
  }
  // 회원 목록(가입 순)
  const fresh = acc.getDataRange().getValues();
  const users = fresh.slice(1).filter(r => r[0]);
  const on = cache.getAll(users.map(r => "on_" + r[0]));
  const ts = v => v ? new Date(v).getTime() : 0;
  const v = SpreadsheetApp.getActiveSpreadsheet().getSheetByName("visits");
  const today = today_();
  let todayVisits = 0;
  if (v) {
    const vr = v.getDataRange().getValues();
    for (let i = vr.length - 1; i >= 1; i--) {
      if (Utilities.formatDate(new Date(vr[i][0]), "Asia/Seoul", "yyyyMMdd") !== today) break;
      todayVisits++;
    }
  }
  return {
    ok: true, today: todayVisits,
    members: users.map(r => ({
      id: String(r[0]), login: String(r[1]), nick: String(r[2]), joined: ts(r[4]), last: ts(r[5]), count: Number(r[6] || 0),
      dev: String(r[7] || ""), mail: !!String(r[8] || "").trim(), adm: isAdm_(r[9]), st: stOf_(r[10]), on: !!on["on_" + r[0]],
    })),
  };
}

// 보관 기간이 지난 채팅·접속 기록을 하루 한 번 지운다(시트는 시간 순으로 쌓인다). 잠근 상태에서 부른다.
function purge_() {
  const props = PropertiesService.getScriptProperties();
  const day = today_();
  if (props.getProperty("purged") === day) return;
  props.setProperty("purged", day);
  const ss = SpreadsheetApp.getActiveSpreadsheet();
  [["chat", CHAT_DAYS], ["visits", VISIT_DAYS]].forEach(([name, days]) => {
    const sh = ss.getSheetByName(name);
    if (!sh) return;
    const cut = Date.now() - days * 864e5;
    const v = sh.getDataRange().getValues();
    let n = 0;
    while (n + 1 < v.length && v[n + 1][0] && new Date(v[n + 1][0]).getTime() < cut) n++;
    if (n > 0) sh.deleteRows(2, n);
  });
}

// ───────── 가상 투자 리그 ─────────
const leagueSheet_ = () => sheet_("league", ["시각", "계정 ID", "닉네임", "월", "종목코드", "종목명", "구분", "수량", "가격", "금액"]);
const month_ = d => Utilities.formatDate(d || new Date(), "Asia/Seoul", "yyyyMM");
const prevMonth_ = m => { const y = Number(m.slice(0, 4)), n = Number(m.slice(4)); return n === 1 ? (y - 1) + "12" : y + String(n - 1).padStart(2, "0"); };
const txt_ = v => String(v).replace(/^'/, "");
// 네이버 현재가 {code: {n 종목명, p 가격, r 등락률, o 정규장 중}} (30초 캐시)
function prices_(codes) {
  const cache = CacheService.getScriptCache(), out = {}, need = [];
  codes.forEach(c => { const h = cache.get("px_" + c); if (h) out[c] = JSON.parse(h); else need.push(c); });
  for (let i = 0; i < need.length; i += 20) {
    try {
      const r = UrlFetchApp.fetch("https://polling.finance.naver.com/api/realtime/domestic/stock/" + need.slice(i, i + 20).join(","), { muteHttpExceptions: true });
      (JSON.parse(r.getContentText()).datas || []).forEach(x => {
        const v = { n: String(x.stockName), p: Number(String(x.closePrice).replace(/,/g, "")), r: Number(x.fluctuationsRatio || 0), o: x.marketStatus === "OPEN" };
        if (v.p > 0) { out[x.itemCode] = v; cache.put("px_" + x.itemCode, JSON.stringify(v), 30); }
      });
    } catch (err) {}
  }
  return out;
}
// 네이버 코스피·코스닥 지수 {KOSPI: {v, c 전일 대비, r 등락률, o 정규장 중}} (20초 캐시)
function index_() {
  const cache = CacheService.getScriptCache(), hit = cache.get("idx");
  if (hit) return JSON.parse(hit);
  const out = {};
  try {
    const r = UrlFetchApp.fetch("https://polling.finance.naver.com/api/realtime/domestic/index/KOSPI,KOSDAQ", { muteHttpExceptions: true });
    (JSON.parse(r.getContentText()).datas || []).forEach(x => {
      const down = ["4", "5"].indexOf(String((x.compareToPreviousPrice || {}).code)) >= 0;
      const c = Math.abs(Number(x.compareToPreviousClosePriceRaw || 0)), rr = Math.abs(Number(x.fluctuationsRatioRaw || 0));
      const v = Number(x.closePriceRaw || 0);
      if (v > 0) out[x.itemCode] = { v: v, c: down ? -c : c, r: down ? -rr : rr, o: x.marketStatus === "OPEN" };
    });
    if (Object.keys(out).length) cache.put("idx", JSON.stringify(out), 20);
  } catch (err) {}
  return out;
}
// 종목 일봉 차트: 브라우저는 네이버·야후 직접 호출이 CORS·403으로 막혀 서버 경유로 받는다 (로그인 불필요)
function chart_(req) {
  const code = String(req.code || "");
  if (!/^[0-9A-Z]{6}$/.test(code)) return { ok: false, reason: "bad_code" };
  const cache = CacheService.getScriptCache(), hit = cache.get("ch_" + code);
  if (hit) return { ok: true, rows: JSON.parse(hit) };
  const sfxs = /코스닥|KOSDAQ/i.test(String(req.market || "")) ? [".KQ", ".KS"] : [".KS", ".KQ"];
  for (let i = 0; i < sfxs.length; i++) {
    try {
      const r = UrlFetchApp.fetch("https://query1.finance.yahoo.com/v8/finance/chart/" + code + sfxs[i] + "?range=1y&interval=1d", { muteHttpExceptions: true, headers: { "User-Agent": "Mozilla/5.0" } });
      const res = (JSON.parse(r.getContentText()).chart.result || [])[0];
      if (!res || !res.timestamp) continue;
      const q = res.indicators.quote[0], rows = [];
      res.timestamp.forEach(function (t, j) {
        const o = q.open[j], h = q.high[j], l = q.low[j], c = q.close[j];
        if (o == null || h == null || l == null || c == null) return;
        const day = Utilities.formatDate(new Date(t * 1000), "Asia/Seoul", "yyyy-MM-dd");
        const row = [day, Math.round(o), Math.round(h), Math.round(l), Math.round(c), Math.round(q.volume[j] || 0)];
        if (rows.length && rows[rows.length - 1][0] === day) rows[rows.length - 1] = row; else rows.push(row);
      });
      if (rows.length > 5) {
        const out = rows.slice(-160);
        cache.put("ch_" + code, JSON.stringify(out), 1800);
        return { ok: true, rows: out };
      }
    } catch (err) {}
  }
  return { ok: false, reason: "no_data" };
}
// 공개 시세: 페이지가 장중에 시그널 종목 현재가와 지수를 30초마다 받아 간다 (로그인 불필요, 최대 30종목)
function px_(req) {
  try { runStops_(); } catch (err) {}   // 장중 실시간 가격 확인 때마다 손절·예약매도도 함께 확인한다(25초에 한 번만 실제로 돈다)
  const codes = (Array.isArray(req.codes) ? req.codes : []).map(String).filter(c => /^[0-9A-Z]{6}$/.test(c)).slice(0, 30);
  return { ok: true, at: Utilities.formatDate(new Date(), "Asia/Seoul", "yyyy-MM-dd HH:mm:ss"), s: codes.length ? prices_(codes) : {}, i: index_() };
}
// 한 달 거래 기록 → 회원별 {nick, cash, pos{code: {n, q, cost}}, t 거래 수}
function book_(rows, month) {
  const b = {};
  rows.forEach(r => {
    if (txt_(r[3]) !== month) return;
    const id = String(r[1]), code = txt_(r[4]), q = Number(r[7]), amt = Number(r[9]);
    const u = b[id] || (b[id] = { nick: "", cash: LEAGUE_CASH, pos: {}, t: 0 });
    u.nick = String(r[2]); u.t++;
    const p = u.pos[code] || (u.pos[code] = { n: String(r[5]), q: 0, cost: 0 });
    if (r[6] === "매수") { u.cash -= amt; p.cost += amt; p.q += q; }
    else { p.cost -= p.q ? p.cost / p.q * q : 0; p.q -= q; u.cash += amt; }
    if (p.q <= 0) delete u.pos[code];
  });
  return b;
}
function ranking_(book) {
  const codes = [];
  Object.values(book).forEach(u => Object.keys(u.pos).forEach(c => { if (codes.indexOf(c) < 0) codes.push(c); }));
  const px = prices_(codes);
  return Object.keys(book).map(id => {
    const u = book[id]; let v = u.cash;
    const hold = Object.keys(u.pos).map(c => {
      const p = u.pos[c], cur = px[c] ? px[c].p : p.cost / p.q;
      v += cur * p.q;
      return { code: c, name: p.n, qty: p.q, avg: Math.round(p.cost / p.q), price: cur, rate: px[c] ? px[c].r : 0 };
    });
    return { id: id, nick: u.nick, cash: Math.round(u.cash), value: Math.round(v), ret: (v / LEAGUE_CASH - 1) * 100, trades: u.t, hold: hold };
  }).sort((a, b) => b.value - a.value);
}
// 지난달 1위 {id, nick, ret}. 새 달에 처음 물을 때 한 번 계산해 둔다(보유 종목은 그때 가격, 보통 전달 마지막 종가로 평가)
function champ_(rows, month) {
  const props = PropertiesService.getScriptProperties(), key = "champ_" + prevMonth_(month);
  const h = props.getProperty(key);
  if (h) return h === "none" ? null : JSON.parse(h);
  if (!rows){ const sh = SpreadsheetApp.getActiveSpreadsheet().getSheetByName("league"); rows = sh ? sh.getDataRange().getValues().slice(1) : []; }
  const r = ranking_(book_(rows, prevMonth_(month)))[0];
  const c = r ? { id: r.id, nick: r.nick, ret: r.ret } : null;
  props.setProperty(key, c ? JSON.stringify(c) : "none");
  return c;
}
function champId_() { const c = champ_(null, month_()); return c ? c.id : ""; }
// ───────── 가상 리그 손절가·예약 매도가 ─────────
// league_stop 한 줄에 손절가(4열)와 예약매도가(6열)를 함께 둔다. 둘 다 설정할 수 있고 먼저 닿는 쪽이 실행된다.
function stopSheet_() {
  const sh = sheet_("league_stop", ["계정 ID", "월", "종목코드", "손절가", "설정 시각", "예약매도가"]);
  if (!sh.getRange(1, 6).getValue()) sh.getRange(1, 6).setValue("예약매도가");   // 손절만 있던 기존 시트에 열 추가
  return sh;
}
// 이번 달 자동 매도 설정 목록 [{id, code, stop, target}]
function stops_(month) {
  const sh = SpreadsheetApp.getActiveSpreadsheet().getSheetByName("league_stop");
  if (!sh) return [];
  return sh.getDataRange().getValues().slice(1)
    .filter(r => r[0] && txt_(r[1]) === month && (Number(r[3]) > 0 || Number(r[5]) > 0))
    .map(r => ({ id: String(r[0]), code: txt_(r[2]), stop: Number(r[3]) || 0, target: Number(r[5]) || 0 }));
}
// 자동 매도 설정 저장(kind: "stop" 손절가 / "target" 예약매도가, price 가 0 이면 그쪽만 해제). 잠근 상태에서 부른다.
function setStop_(id, month, code, price, kind) {
  const sh = stopSheet_(), rows = sh.getDataRange().getValues();
  const k = rows.findIndex((r, i) => i > 0 && String(r[0]) === id && txt_(r[1]) === month && txt_(r[2]) === code);
  const col = kind === "target" ? 6 : 4;
  if (k > 0) {
    const other = Number(rows[k][kind === "target" ? 3 : 5]) || 0;
    if (!(price > 0) && !(other > 0)) { sh.deleteRow(k + 1); return; }
    sh.getRange(k + 1, col).setValue(price > 0 ? price : "");
    sh.getRange(k + 1, 5).setValue(new Date());
  } else if (price > 0) {
    sh.appendRow([id, "'" + month, "'" + code, kind === "target" ? "" : price, new Date(), kind === "target" ? price : ""]);
  }
}
// 손절·예약매도 설정을 모두 지운다. 잠근 상태에서 부른다.
function clearStops_(id, month, code) {
  const sh = stopSheet_(), rows = sh.getDataRange().getValues();
  const k = rows.findIndex((r, i) => i > 0 && String(r[0]) === id && txt_(r[1]) === month && txt_(r[2]) === code);
  if (k > 0) sh.deleteRow(k + 1);
}
// 손절·예약매도 확인·실행: 정규장 중 현재가가 손절가 이하이거나 예약매도가 이상인 보유 종목을 전량 가상 매도한다.
// 서버 타이머가 없어 리그 조회와 실시간 가격 확인(px) 때 돈다. 25초에 한 번만 실제로 확인한다.
// 반환: 이번에 실행된 자동 매도 [{id, name, qty, price, kind, trigger}]
function runStops_(force) {
  const cache = CacheService.getScriptCache();
  if (!force && cache.get("stop_chk")) return [];
  cache.put("stop_chk", "1", 25);
  const month = month_(), list = stops_(month);
  if (!list.length) return [];
  const px = prices_([...new Set(list.map(x => x.code))]);
  const hit = [];
  list.forEach(x => {
    const q = px[x.code];
    if (!q || !q.o) return;
    if (x.stop > 0 && q.p <= x.stop) hit.push({ ...x, kind: "stop", trigger: x.stop });
    else if (x.target > 0 && q.p >= x.target) hit.push({ ...x, kind: "target", trigger: x.target });
  });
  if (!hit.length) return [];
  const lock = LockService.getScriptLock();
  lock.waitLock(10000);
  try {
    const sh = leagueSheet_(), rows = sh.getDataRange().getValues().slice(1), book = book_(rows, month), done = [];
    hit.forEach(x => {
      const u = book[x.id], pos = u && u.pos[x.code];
      clearStops_(x.id, month, x.code);   // 실행했거나 보유가 없으면 손절·예약매도 설정을 모두 지운다
      if (!pos || !(pos.q > 0)) return;
      const p = px[x.code].p, amt = Math.round(pos.q * p * (1 - SELL_FEE));
      sh.appendRow([new Date(), x.id, u.nick, "'" + month, "'" + x.code, px[x.code].n, x.kind === "target" ? "예약매도" : "손절", pos.q, p, amt]);
      done.push({ id: x.id, name: px[x.code].n, qty: pos.q, price: p, kind: x.kind, trigger: x.trigger, stop: x.trigger });
      cache.put("stop_msg_" + x.id, JSON.stringify(done.filter(d => d.id === x.id)), 86400);
    });
    return done;
  } finally {
    lock.releaseLock();
  }
}
function league_(req) {
  const cache = CacheService.getScriptCache();
  const me = who_(cache, req.token);
  if (!me) return { ok: false, reason: "expired" };
  const sh = leagueSheet_(), month = month_();
  let stopped = [];
  try { stopped = runStops_(true).filter(d => d.id === me.id); } catch (err) {}
  if (req.op === "stop" || req.op === "target") {
    const code = String(req.code || ""), price = Math.floor(Number(req.price || 0)), kind = req.op;
    if (!/^[0-9A-Z]{6}$/.test(code) || price < 0 || price > 1e9) return { ok: false, reason: kind === "target" ? "bad_target" : "bad_stop" };
    const lock = LockService.getScriptLock();
    lock.waitLock(10000);
    try {
      const u = book_(sh.getDataRange().getValues().slice(1), month)[me.id];
      if (price > 0 && (!u || !u.pos[code])) return { ok: false, reason: "no_stock" };
      if (price > 0) {   // 손절가와 예약매도가를 함께 걸 때는 손절가가 예약매도가보다 낮아야 한다
        const cur = stops_(month).find(x => x.id === me.id && x.code === code);
        const stop = kind === "stop" ? price : (cur ? cur.stop : 0);
        const target = kind === "target" ? price : (cur ? cur.target : 0);
        if (stop > 0 && target > 0 && stop >= target) return { ok: false, reason: "bad_range" };
      }
      setStop_(me.id, month, code, price, kind);
    } finally {
      lock.releaseLock();
    }
  }
  if (req.op === "buy" || req.op === "sell") {
    const code = String(req.code || ""), q = Math.floor(Number(req.qty || 0));
    if (!/^[0-9A-Z]{6}$/.test(code) || !(q > 0) || q > 1e7) return { ok: false, reason: "bad_order" };
    const px = prices_([code])[code];
    if (!px) return { ok: false, reason: "no_price" };
    if (!px.o) return { ok: false, reason: "closed" };
    const lock = LockService.getScriptLock();
    lock.waitLock(10000);
    try {
      const u = book_(sh.getDataRange().getValues().slice(1), month)[me.id] || { cash: LEAGUE_CASH, pos: {} };
      if (req.op === "buy") {
        const amt = Math.round(q * px.p * (1 + BUY_FEE));
        if (amt > u.cash) return { ok: false, reason: "no_cash" };
        sh.appendRow([new Date(), me.id, me.nick, "'" + month, "'" + code, px.n, "매수", q, px.p, amt]);
      } else {
        if (!u.pos[code] || u.pos[code].q < q) return { ok: false, reason: "no_stock" };
        sh.appendRow([new Date(), me.id, me.nick, "'" + month, "'" + code, px.n, "매도", q, px.p, Math.round(q * px.p * (1 - SELL_FEE))]);
        if (q >= u.pos[code].q) clearStops_(me.id, month, code);   // 전량 팔면 손절·예약매도 설정도 해제
      }
    } finally {
      lock.releaseLock();
    }
  }
  const rows = sh.getDataRange().getValues().slice(1);
  const rank = ranking_(book_(rows, month));
  const k = rank.findIndex(r => r.id === me.id);
  const mine = k >= 0 ? rank[k] : { cash: LEAGUE_CASH, value: LEAGUE_CASH, ret: 0, hold: [], trades: 0 };
  const myStops = {};
  stops_(month).forEach(x => { if (x.id === me.id) myStops[x.code] = x; });
  mine.hold.forEach(h => { const x = myStops[h.code]; h.stop = x ? x.stop : 0; h.target = x ? x.target : 0; });
  if (!stopped.length) {   // 다른 화면의 가격 확인으로 실행된 자동 매도 안내를 한 번 보여 준다
    const notice = cache.get("stop_msg_" + me.id);
    if (notice) { stopped = JSON.parse(notice); cache.remove("stop_msg_" + me.id); }
  }
  let quote = null;
  if (req.code && /^[0-9A-Z]{6}$/.test(String(req.code))) quote = prices_([String(req.code)])[String(req.code)] || null;
  return {
    ok: true, month: month, start: LEAGUE_CASH, cash: mine.cash, value: mine.value, ret: mine.ret, hold: mine.hold, trades: mine.trades,
    myRank: k + 1, players: rank.length, quote: quote, champ: champ_(rows, month), stopped: stopped,
    rank: rank.slice(0, 50).map(r => ({ nick: r.nick, ret: r.ret, value: r.value, trades: r.trades, me: r.id === me.id })),
  };
}
// 응원 AI: ai 를 주면 바꾸고, 회원 수를 돌려준다
function cheer_(req) {
  const cache = CacheService.getScriptCache();
  const me = who_(cache, req.token);
  if (!me) return { ok: false, reason: "expired" };
  if (req.ai !== undefined) {
    const ai = String(req.ai);
    if (ai && AIS.indexOf(ai) < 0) return { ok: false, reason: "bad" };
    const lock = LockService.getScriptLock();
    lock.waitLock(10000);
    try {
      const acc = sheet_("accounts", ACC_HEAD), rows = acc.getDataRange().getValues();
      const k = rows.findIndex((r, i) => i > 0 && String(r[0]) === me.id);
      if (k > 0) acc.getRange(k + 1, 13).setValue(ai);
    } finally {
      lock.releaseLock();
    }
    cache.remove("accs");
  }
  const list = accounts_(cache), counts = {};
  list.forEach(u => { if (AIS.indexOf(u.ai) >= 0) counts[u.ai] = (counts[u.ai] || 0) + 1; });
  return { ok: true, counts: counts, mine: (list.find(u => u.id === me.id) || {}).ai || "" };
}

function doPost(e) {
  if (e && e.postData) {
    try {
      const q = JSON.parse(e.postData.contents || "{}");
      if (q.action === "chat_poll" || q.action === "chat_send" || q.action === "chat_del") return out_(chat_(q));
      if (q.action === "admin") return out_(admin_(q));
      if (q.action === "league") return out_(league_(q));
      if (q.action === "px") return out_(px_(q));
      if (q.action === "chart") return out_(chart_(q));
      if (q.action === "cheer") return out_(cheer_(q));
    } catch (err) {
      return out_({ ok: false, reason: "error" });
    }
  }
  const lock = LockService.getScriptLock();
  lock.waitLock(10000);
  try {
    const req = JSON.parse(e.postData.contents || "{}");
    const dev = String(req.id || "").slice(0, 40);
    if (!/^[a-z0-9-]{8,40}$/.test(dev)) return out_({ ok: false, reason: "bad_id" });
    const app = req.app ? "앱" : "브라우저";
    const kind = String(req.dev || "").slice(0, 10);
    const now = new Date();
    const acc = sheet_("accounts", ACC_HEAD);
    const ses = sheet_("sessions", ["로그인 토큰", "계정 ID", "기기 ID", "로그인 시각"]);
    const rows = acc.getDataRange().getValues();
    ACC_HEAD.forEach((h, c) => { if (c >= 8 && rows[0][c] !== h) acc.getRange(1, c + 1).setValue(h); });   // 예전 시트에 칸 추가
    try { purge_(); } catch (err) {}
    const mailOf = i => String(rows[i][8] || "").trim();
    const delSessions = accId => {
      const s = ses.getDataRange().getValues();
      for (let k = s.length - 1; k >= 1; k--) if (s[k][1] === accId) ses.deleteRow(k + 1);
    };
    const byCol = (c, v) => rows.findIndex((r, i) => i > 0 && String(r[c]).toLowerCase() === v.toLowerCase());
    const byId = id => rows.findIndex((r, i) => i > 0 && r[0] === id);
    const newSession = (accId, prefix) => {
      const token = (prefix || "") + rand_(40);
      ses.appendRow([token, accId, dev, now]);
      return token;
    };
    const touch = i => acc.getRange(i + 1, 6, 1, 3).setValues([[now, Number(rows[i][6] || 0) + 1, kind + "·" + app]]);
    const visit = nick => sheet_("visits", ["접속 시각", "닉네임", "기기 ID", "앱 설치", "기기"]).appendRow([now, nick || "익명", dev, app, kind]);

    if (req.action === "signup" || req.action === "login") {
      const login = String(req.login || "").trim();
      const nick = String(req.nick || "").trim();
      const pw = String(req.pw || "");
      const mail = String(req.mail || "").trim();
      if (!LOGIN_RE.test(login)) return out_({ ok: false, reason: "bad_login" });
      if (req.action === "signup" && !NICK_RE.test(nick)) return out_({ ok: false, reason: "invalid" });
      if (req.action === "signup" && mail && (mail.length > 254 || !MAIL_RE.test(mail))) return out_({ ok: false, reason: "bad_mail" });
      if (req.action === "signup" && req.agree !== true) return out_({ ok: false, reason: "no_agree" });
      const rtoken = req.action === "login" ? String(req.rtoken || "") : "";
      if (!rtoken && (pw.length < 4 || pw.length > 30)) return out_({ ok: false, reason: "pw_len" });
      const cache = CacheService.getScriptCache();
      const failKey = "fail_" + login.toLowerCase();
      const fails = Number(cache.get(failKey) || 0);
      if (fails >= MAX_FAIL) return out_({ ok: false, reason: "locked" });
      const i = byCol(1, login);
      if (req.action === "signup") {
        if (i > 0) return out_({ ok: false, reason: "login_taken" });
        if (byCol(2, nick) > 0) return out_({ ok: false, reason: "taken" });
        const id = rand_(12);
        acc.appendRow([id, login, nick, hash_(rand_(16), pw), now, now, 1, kind + "·" + app, mail, "", "", now]);
        cache.remove("accs");   // 채팅 참여자 목록에 바로 보이게
        visit(nick);
        return out_({ ok: true, nick: nick, token: newSession(id), mail: !!mail, rtoken: req.remember ? newSession(id, "r_") : "" });
      }
      if (i < 0) return out_({ ok: false, reason: "no_account" });
      if (stOf_(rows[i][10]) === "차단") return out_({ ok: false, reason: "blocked" });
      const stored = String(rows[i][3] || "");
      if (rtoken) {   // 저장된 로그인 키로 로그인
        const ok = /^r_/.test(rtoken) && ses.getDataRange().getValues().some((r, k) => k > 0 && r[0] === rtoken && r[1] === rows[i][0]);
        if (!ok) return out_({ ok: false, reason: "saved_expired" });
      } else if (!stored) {
        acc.getRange(i + 1, 4).setValue(hash_(rand_(16), pw));   // 운영자가 초기화한 계정: 새 비밀번호로 저장
      } else if (hash_(stored.split(":")[0], pw) !== stored) {
        cache.put(failKey, String(fails + 1), LOCK_SEC);
        return out_({ ok: false, reason: "wrong_pw", left: MAX_FAIL - fails - 1 });
      }
      cache.remove(failKey);
      touch(i);
      visit(rows[i][2]);
      return out_({ ok: true, nick: String(rows[i][2]), token: newSession(rows[i][0]), mail: !!mailOf(i), adm: isAdm_(rows[i][9]), champ: String(rows[i][0]) === champId_(),
        rtoken: rtoken || (req.remember ? newSession(rows[i][0], "r_") : "") });
    }

    // 비밀번호 찾기 1단계: 등록한 이메일로 인증번호 보내기
    if (req.action === "reset_req") {
      const login = String(req.login || "").trim();
      if (!LOGIN_RE.test(login)) return out_({ ok: false, reason: "bad_login" });
      const i = byCol(1, login);
      if (i < 0) return out_({ ok: false, reason: "no_account" });
      if (stOf_(rows[i][10]) === "차단") return out_({ ok: false, reason: "blocked" });
      const mail = mailOf(i);
      if (!mail) return out_({ ok: false, reason: "no_mail" });
      const cache = CacheService.getScriptCache();
      const key = "code_" + rows[i][0];
      if (cache.get(key)) return out_({ ok: false, reason: "wait", to: mask_(mail) });
      if (mailCount_(rows[i][0]) >= CODE_DAY) return out_({ ok: false, reason: "day_limit" });
      if (MailApp.getRemainingDailyQuota() < 1) return out_({ ok: false, reason: "quota" });
      const code = String(parseInt(rand_(10), 16) % 1000000).padStart(6, "0");
      MailApp.sendEmail({
        to: mail, name: MAIL_NAME,
        subject: "[" + MAIL_NAME + "] 비밀번호 찾기 인증번호 " + code,
        body: rows[i][2] + "님, 비밀번호 찾기 인증번호는 " + code + " 입니다.\n\n"
          + "10분 안에 매매기록 페이지의 비밀번호 찾기 창에 입력해 주세요.\n"
          + "직접 요청하지 않았다면 이 메일은 무시하셔도 됩니다. 비밀번호는 바뀌지 않습니다.",
      });
      cache.put(key, JSON.stringify({ h: hash_(String(rows[i][0]), code), n: 0 }), CODE_SEC);
      mailCount_(rows[i][0], true);
      return out_({ ok: true, to: mask_(mail) });
    }

    // 비밀번호 찾기 2단계: 인증번호 확인 후 새 비밀번호로 바꾸고 로그인
    if (req.action === "reset") {
      const login = String(req.login || "").trim();
      const code = String(req.code || "").replace(/\D/g, "");
      const pw = String(req.pw || "");
      if (pw.length < 4 || pw.length > 30) return out_({ ok: false, reason: "pw_len" });
      const i = LOGIN_RE.test(login) ? byCol(1, login) : -1;
      if (i < 0) return out_({ ok: false, reason: "no_account" });
      if (stOf_(rows[i][10]) === "차단") return out_({ ok: false, reason: "blocked" });
      const cache = CacheService.getScriptCache();
      const key = "code_" + rows[i][0];
      const saved = JSON.parse(cache.get(key) || "null");
      if (!saved || saved.n >= MAX_FAIL) return out_({ ok: false, reason: "code_expired" });
      if (hash_(String(rows[i][0]), code) !== saved.h) {
        saved.n += 1;
        cache.put(key, JSON.stringify(saved), CODE_SEC);
        return out_({ ok: false, reason: "wrong_code", left: MAX_FAIL - saved.n });
      }
      cache.remove(key);
      cache.remove("fail_" + login.toLowerCase());
      acc.getRange(i + 1, 4).setValue(hash_(rand_(16), pw));
      delSessions(rows[i][0]);   // 다른 기기는 모두 로그아웃
      touch(i);
      visit(rows[i][2]);
      return out_({ ok: true, nick: String(rows[i][2]), token: newSession(rows[i][0]), mail: true, adm: isAdm_(rows[i][9]) });
    }

    // 로그인한 계정에 이메일 등록·변경
    if (req.action === "setmail") {
      const mail = String(req.mail || "").trim();
      if (mail.length > 254 || !MAIL_RE.test(mail)) return out_({ ok: false, reason: "bad_mail" });
      const s = ses.getDataRange().getValues();
      const hit = s.find((r, k) => k > 0 && r[0] === req.token);
      const i = hit ? byId(hit[1]) : -1;
      if (i < 0) return out_({ ok: false, reason: "expired" });
      acc.getRange(i + 1, 9).setValue(mail);
      return out_({ ok: true, mail: true });
    }

    // 회원 탈퇴: 비밀번호 확인 후 계정과 관련 기록을 지운다
    if (req.action === "withdraw") {
      const s = ses.getDataRange().getValues();
      const hit = s.find((r, k) => k > 0 && r[0] === req.token);
      const i = hit ? byId(hit[1]) : -1;
      if (i < 0) return out_({ ok: false, reason: "expired" });
      if (isAdm_(rows[i][9])) return out_({ ok: false, reason: "is_admin" });
      const stored = String(rows[i][3] || ""), pw = String(req.pw || "");
      if (!stored || hash_(stored.split(":")[0], pw) !== stored) return out_({ ok: false, reason: "wrong_pw" });
      const id = String(rows[i][0]), nick = String(rows[i][2]);
      const cache = CacheService.getScriptCache();
      // 로그인 기록(저장 로그인 키 포함)
      for (let k = s.length - 1; k >= 1; k--) if (String(s[k][1]) === id){ cache.remove("tok_" + s[k][0]); ses.deleteRow(k + 1); }
      // 보낸 채팅과 받은 1:1 대화
      const ch = chatSheet_(), cv = ch.getDataRange().getValues();
      for (let k = cv.length - 1; k >= 1; k--) if (String(cv[k][1]) === id || String(cv[k][3]) === id) ch.deleteRow(k + 1);
      // 접속 기록의 닉네임
      const lg = SpreadsheetApp.getActiveSpreadsheet().getSheetByName("league");
      if (lg) { const lv = lg.getDataRange().getValues(); for (let k = lv.length - 1; k >= 1; k--) if (String(lv[k][1]) === id) lg.deleteRow(k + 1); }
      const ls = SpreadsheetApp.getActiveSpreadsheet().getSheetByName("league_stop");
      if (ls) { const sv = ls.getDataRange().getValues(); for (let k = sv.length - 1; k >= 1; k--) if (String(sv[k][0]) === id) ls.deleteRow(k + 1); }
      const vs = SpreadsheetApp.getActiveSpreadsheet().getSheetByName("visits");
      if (vs) {
        const vv = vs.getDataRange().getValues();
        if (vv.length > 1 && vv.slice(1).some(r => String(r[1]) === nick)) vs.getRange(2, 2, vv.length - 1, 1).setValues(vv.slice(1).map(r => [String(r[1]) === nick ? "탈퇴 회원" : r[1]]));
      }
      // 비밀번호 찾기 메일 기록
      const props = PropertiesService.getScriptProperties();
      Object.keys(props.getProperties()).forEach(k => { if (k.indexOf("mail_") === 0 && k.slice(-id.length - 1) === "_" + id) props.deleteProperty(k); });
      cache.remove("code_" + id); cache.remove("on_" + id);
      acc.deleteRow(i + 1);
      // 채팅 캐시는 다음 확인 때 시트에서 다시 만든다
      const ids = rows.slice(1).map(r => String(r[0])).filter(Boolean);
      cache.removeAll(["accs", "c_all"].concat(ids.map(a => "c_in_" + a), ids.map(a => roomKey_(a, id))));
      return out_({ ok: true, withdrawn: true });
    }

    if (req.action === "logout") {
      const s = ses.getDataRange().getValues();
      for (let k = s.length - 1; k >= 1; k--) if (s[k][0] === req.token) ses.deleteRow(k + 1);
      return out_({ ok: true });
    }

    // visit: 로그인 토큰이 있으면 그 계정으로, 없으면 익명으로 기록
    if (req.token) {
      const s = ses.getDataRange().getValues();
      const hit = s.find((r, k) => k > 0 && r[0] === req.token);
      const i = hit ? byId(hit[1]) : -1;
      if (i > 0 && stOf_(rows[i][10]) === "차단") { visit(""); return out_({ ok: true, nick: "", expired: true, blocked: true }); }
      if (i > 0) { touch(i); visit(rows[i][2]); return out_({ ok: true, nick: String(rows[i][2]), mail: !!mailOf(i), adm: isAdm_(rows[i][9]), champ: String(rows[i][0]) === champId_() }); }
      visit("");
      return out_({ ok: true, nick: "", expired: true });
    }
    visit("");
    return out_({ ok: true, nick: "" });
  } catch (err) {
    return out_({ ok: false, reason: "error" });
  } finally {
    lock.releaseLock();
  }
}
