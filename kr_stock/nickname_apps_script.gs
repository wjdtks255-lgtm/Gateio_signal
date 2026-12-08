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
 *  - accounts: 계정 ID, 아이디, 닉네임, 비밀번호(암호화된 값), 가입일, 마지막 접속, 접속 횟수, 마지막 기기, 이메일
 *  - sessions: 로그인 토큰, 계정 ID, 기기 ID, 로그인 시각
 *  - visits  : 접속 시각, 닉네임, 기기 ID, 앱 설치, 기기
 * 운영자 관리
 *  - 닉네임 바꾸기: accounts 의 닉네임 칸을 고친다(로그인한 기기에도 다음 접속 때 반영).
 *  - 계정 지우기: accounts 에서 그 줄을 지운다(모든 기기에서 로그아웃).
 *  - 비밀번호 초기화: 비밀번호 칸을 비운다(다음 로그인 때 입력한 비밀번호가 새 비밀번호가 된다).
 * 비밀번호 찾기: 등록한 이메일로 6자리 인증번호(10분 유효)를 보낸다. 같은 아이디는 10분에 1번, 하루 3번까지.
 *  - 메일은 이 스크립트를 배포한 구글 계정의 Gmail 로 나간다(개인 계정은 하루 100통 한도).
 *  - 이 기능 때문에 처음 배포·새 버전 배포 때 '메일 보내기' 권한을 허용해야 한다.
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

function doPost(e) {
  const lock = LockService.getScriptLock();
  lock.waitLock(10000);
  try {
    const req = JSON.parse(e.postData.contents || "{}");
    const dev = String(req.id || "").slice(0, 40);
    if (!/^[a-z0-9-]{8,40}$/.test(dev)) return out_({ ok: false, reason: "bad_id" });
    const app = req.app ? "앱" : "브라우저";
    const kind = String(req.dev || "").slice(0, 10);
    const now = new Date();
    const acc = sheet_("accounts", ["계정 ID", "아이디", "닉네임", "비밀번호(암호화)", "가입일", "마지막 접속", "접속 횟수", "마지막 기기", "이메일"]);
    const ses = sheet_("sessions", ["로그인 토큰", "계정 ID", "기기 ID", "로그인 시각"]);
    const rows = acc.getDataRange().getValues();
    if (rows[0].length < 9 || rows[0][8] !== "이메일") acc.getRange(1, 9).setValue("이메일");   // 예전 시트에 칸 추가
    const mailOf = i => String(rows[i][8] || "").trim();
    const delSessions = accId => {
      const s = ses.getDataRange().getValues();
      for (let k = s.length - 1; k >= 1; k--) if (s[k][1] === accId) ses.deleteRow(k + 1);
    };
    const byCol = (c, v) => rows.findIndex((r, i) => i > 0 && String(r[c]).toLowerCase() === v.toLowerCase());
    const byId = id => rows.findIndex((r, i) => i > 0 && r[0] === id);
    const newSession = accId => {
      const token = rand_(40);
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
      if (pw.length < 4 || pw.length > 30) return out_({ ok: false, reason: "pw_len" });
      const cache = CacheService.getScriptCache();
      const failKey = "fail_" + login.toLowerCase();
      const fails = Number(cache.get(failKey) || 0);
      if (fails >= MAX_FAIL) return out_({ ok: false, reason: "locked" });
      const i = byCol(1, login);
      if (req.action === "signup") {
        if (i > 0) return out_({ ok: false, reason: "login_taken" });
        if (byCol(2, nick) > 0) return out_({ ok: false, reason: "taken" });
        const id = rand_(12);
        acc.appendRow([id, login, nick, hash_(rand_(16), pw), now, now, 1, kind + "·" + app, mail]);
        visit(nick);
        return out_({ ok: true, nick: nick, token: newSession(id), mail: !!mail });
      }
      if (i < 0) return out_({ ok: false, reason: "no_account" });
      const stored = String(rows[i][3] || "");
      if (!stored) {
        acc.getRange(i + 1, 4).setValue(hash_(rand_(16), pw));   // 운영자가 초기화한 계정: 새 비밀번호로 저장
      } else if (hash_(stored.split(":")[0], pw) !== stored) {
        cache.put(failKey, String(fails + 1), LOCK_SEC);
        return out_({ ok: false, reason: "wrong_pw", left: MAX_FAIL - fails - 1 });
      }
      cache.remove(failKey);
      touch(i);
      visit(rows[i][2]);
      return out_({ ok: true, nick: String(rows[i][2]), token: newSession(rows[i][0]), mail: !!mailOf(i) });
    }

    // 비밀번호 찾기 1단계: 등록한 이메일로 인증번호 보내기
    if (req.action === "reset_req") {
      const login = String(req.login || "").trim();
      if (!LOGIN_RE.test(login)) return out_({ ok: false, reason: "bad_login" });
      const i = byCol(1, login);
      if (i < 0) return out_({ ok: false, reason: "no_account" });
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
      return out_({ ok: true, nick: String(rows[i][2]), token: newSession(rows[i][0]), mail: true });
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
      if (i > 0) { touch(i); visit(rows[i][2]); return out_({ ok: true, nick: String(rows[i][2]), mail: !!mailOf(i) }); }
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
