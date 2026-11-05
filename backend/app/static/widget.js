(function () {
  var script = document.currentScript;
  var botId = script && script.getAttribute("data-bot-id");
  if (!botId) return;
  var base = new URL(script.src, location.href).origin;
  var storeKey = "chatloom-visitor-" + botId;
  var visitorId = null;
  var lastId = 0;
  var pollTimer = null;
  var started = false;

  function readVisitor() {
    try { return localStorage.getItem(storeKey); } catch (e) { return null; }
  }
  function saveVisitor(id) {
    try { localStorage.setItem(storeKey, id); } catch (e) { /* storage blocked */ }
  }

  var css =
    ".clw-btn{position:fixed;right:20px;bottom:20px;width:56px;height:56px;border-radius:50%;border:0;background:#1f6f5c;color:#fff;font-size:24px;cursor:pointer;box-shadow:0 4px 14px rgba(0,0,0,.2);z-index:2147483000}" +
    ".clw-panel{position:fixed;right:20px;bottom:88px;width:min(360px,calc(100vw - 32px));height:min(520px,calc(100vh - 120px));background:#fff;border-radius:14px;box-shadow:0 8px 30px rgba(0,0,0,.2);display:none;flex-direction:column;overflow:hidden;font:14px/1.45 system-ui,sans-serif;color:#1d1d1d;z-index:2147483000}" +
    ".clw-panel.open{display:flex}" +
    ".clw-head{background:#1f6f5c;color:#fff;padding:12px 14px;font-weight:600}" +
    ".clw-log{flex:1;overflow-y:auto;padding:12px;background:#f4f4f1;display:flex;flex-direction:column;gap:8px}" +
    ".clw-msg{max-width:80%;padding:8px 11px;border-radius:12px;white-space:pre-wrap;word-break:break-word}" +
    ".clw-in{align-self:flex-end;background:#1f6f5c;color:#fff;border-bottom-right-radius:4px}" +
    ".clw-out{align-self:flex-start;background:#fff;border:1px solid #e3e3df;border-bottom-left-radius:4px}" +
    ".clw-agent{border-color:#e9b949}" +
    ".clw-img{max-width:80%;border-radius:10px;align-self:flex-start}" +
    ".clw-btns{display:flex;flex-wrap:wrap;gap:6px;align-self:flex-start}" +
    ".clw-btns button,.clw-btns a{border:1px solid #1f6f5c;background:#fff;color:#1f6f5c;border-radius:16px;padding:5px 12px;font:inherit;cursor:pointer;text-decoration:none}" +
    ".clw-form{display:flex;border-top:1px solid #e3e3df}" +
    ".clw-form input{flex:1;border:0;padding:12px;font:inherit;outline:none}" +
    ".clw-form button{border:0;background:none;color:#1f6f5c;font-weight:600;padding:0 14px;cursor:pointer}";
  var style = document.createElement("style");
  style.textContent = css;
  document.head.appendChild(style);

  var btn = document.createElement("button");
  btn.className = "clw-btn";
  btn.setAttribute("aria-label", "開啟聊天");
  btn.textContent = "💬";
  var panel = document.createElement("div");
  panel.className = "clw-panel";
  panel.innerHTML =
    '<div class="clw-head">線上客服</div><div class="clw-log" role="log" aria-live="polite"></div>' +
    '<form class="clw-form"><input placeholder="輸入訊息…" aria-label="訊息"><button type="submit">送出</button></form>';
  document.body.appendChild(panel);
  document.body.appendChild(btn);
  var log = panel.querySelector(".clw-log");
  var form = panel.querySelector("form");
  var input = form.querySelector("input");

  function api(path, body) {
    var opts = body ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) } : {};
    return fetch(base + "/api/webchat/" + botId + path, opts).then(function (r) {
      if (!r.ok) throw new Error(r.status);
      return r.json();
    });
  }

  function add(el) {
    log.appendChild(el);
    log.scrollTop = log.scrollHeight;
  }

  function render(messages) {
    messages.forEach(function (m) {
      if (m.id <= lastId) return;
      lastId = m.id;
      var b = m.body || {};
      if (b.type === "image") {
        var img = document.createElement("img");
        img.className = "clw-img";
        img.src = b.url;
        img.alt = "";
        add(img);
        return;
      }
      var text = b.text || (b.type === "postback" ? "（點擊按鈕）" : "");
      if (text) {
        var div = document.createElement("div");
        div.className = "clw-msg " + (m.sender === "user" ? "clw-in" : "clw-out") + (m.sender === "agent" ? " clw-agent" : "");
        div.textContent = text;
        add(div);
      }
      if (b.buttons && b.buttons.length) {
        var row = document.createElement("div");
        row.className = "clw-btns";
        b.buttons.forEach(function (bt) {
          var el;
          if (bt.url) {
            el = document.createElement("a");
            el.href = bt.url;
            el.target = "_blank";
            el.rel = "noopener";
          } else {
            el = document.createElement("button");
            el.type = "button";
            el.onclick = function () { send(bt.label, bt.payload); };
          }
          el.textContent = bt.label;
          row.appendChild(el);
        });
        add(row);
      }
    });
  }

  function send(text, payload) {
    if (!visitorId) return;
    api("/send", { visitor_id: visitorId, text: text || "", payload: payload || "", after: lastId })
      .then(function (r) { render(r.messages); })
      .catch(function () { /* keep the panel usable; next poll retries */ });
  }

  function poll() {
    if (!visitorId) return;
    fetch(base + "/api/webchat/" + botId + "/messages?visitor_id=" + encodeURIComponent(visitorId) + "&after=" + lastId)
      .then(function (r) { return r.ok ? r.json() : { messages: [] }; })
      .then(function (r) { render(r.messages); })
      .catch(function () {});
  }

  function start() {
    if (started) return;
    started = true;
    // ?cl_ref=CODE on the host page comes from a traffic link; the server records it as the visitor's source.
    var ref = new URLSearchParams(location.search).get("cl_ref");
    api("/session", { visitor_id: readVisitor(), ref: ref })
      .then(function (r) {
        visitorId = r.visitor_id;
        saveVisitor(visitorId);
        panel.querySelector(".clw-head").textContent = r.bot_name;
        render(r.messages);
      })
      .catch(function () { started = false; });
  }

  btn.onclick = function () {
    var open = panel.classList.toggle("open");
    if (open) {
      start();
      input.focus();
      pollTimer = setInterval(poll, 3000);
    } else {
      clearInterval(pollTimer);
    }
  };

  form.onsubmit = function (e) {
    e.preventDefault();
    var text = input.value.trim();
    if (!text) return;
    input.value = "";
    send(text);
  };
})();
