"use strict";

const chatEl = document.getElementById("chat");
const codeEl = document.getElementById("code");
const sendBtn = document.getElementById("send");
const solutionBtn = document.getElementById("ask-solution");
const lessonBtn = document.getElementById("ask-lesson");
const newSessionBtn = document.getElementById("new-session");
const imageInput = document.getElementById("image-input");
const previewEl = document.getElementById("image-preview");
const thumbEl = document.getElementById("image-thumb");
const removeImageBtn = document.getElementById("remove-image");
const statusEl = document.getElementById("status");
const bannerEl = document.getElementById("banner");

const state = {
  image: null,          // data URL للصورة
  imageName: "",
  busy: false,
  maxImageMb: 6,
  maxChars: 12000,
};

/* ---------- أدوات عرض ---------- */

function escapeHtml(text) {
  return String(text)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function inlineFormat(escaped) {
  return escaped
    .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
    .replace(/`([^`]+)`/g, "<code>$1</code>");
}

function formatReply(raw) {
  const parts = String(raw).split(/```/);
  let html = "";
  parts.forEach((chunk, index) => {
    if (index % 2 === 1) {
      const lines = chunk.replace(/^[a-zA-Z0-9+#-]*\n/, "");
      html += "<pre><code>" + escapeHtml(lines.replace(/\s+$/, "")) + "</code></pre>";
      return;
    }
    const blocks = chunk.split(/\n{2,}/);
    blocks.forEach((block) => {
      const lines = block.split("\n").filter((line) => line.trim() !== "");
      if (!lines.length) return;
      const isList = lines.every((line) => /^\s*([-*•]|\d+[.)])\s+/.test(line));
      if (isList) {
        const ordered = /^\s*\d+[.)]\s+/.test(lines[0]);
        const items = lines
          .map((line) => inlineFormat(escapeHtml(line.replace(/^\s*([-*•]|\d+[.)])\s+/, ""))))
          .map((line) => "<li>" + line + "</li>")
          .join("");
        html += ordered ? "<ol>" + items + "</ol>" : "<ul>" + items + "</ul>";
      } else {
        html += "<p>" + lines.map((line) => inlineFormat(escapeHtml(line))).join("<br>") + "</p>";
      }
    });
  });
  return html || "<p></p>";
}

function scrollToBottom() {
  chatEl.scrollTop = chatEl.scrollHeight;
}

function addMessage(role, text, options = {}) {
  const wrap = document.createElement("div");
  wrap.className = "msg " + role + (options.error ? " error" : "");

  const bubble = document.createElement("div");
  bubble.className = "bubble";

  if (options.label) {
    const label = document.createElement("span");
    label.className = "label";
    label.textContent = options.label;
    bubble.appendChild(label);
  }

  if (role === "user") {
    const pre = document.createElement("div");
    pre.textContent = text;
    bubble.appendChild(pre);
  } else if (options.error) {
    bubble.textContent = text;
  } else {
    bubble.innerHTML = formatReply(text);
  }

  wrap.appendChild(bubble);
  chatEl.appendChild(wrap);
  scrollToBottom();
  return wrap;
}

function addTyping() {
  const wrap = document.createElement("div");
  wrap.className = "msg bot";
  wrap.id = "typing";
  wrap.innerHTML =
    '<div class="bubble"><div class="typing"><span></span><span></span><span></span></div></div>';
  chatEl.appendChild(wrap);
  scrollToBottom();
  return wrap;
}

function removeTyping() {
  const typing = document.getElementById("typing");
  if (typing) typing.remove();
}

function setStatus(text, isError = false) {
  statusEl.textContent = text || "";
  statusEl.className = "status" + (isError ? " error" : "");
}

function setBusy(busy) {
  state.busy = busy;
  sendBtn.disabled = busy;
  solutionBtn.disabled = busy;
  lessonBtn.disabled = busy;
  newSessionBtn.disabled = busy;
  sendBtn.textContent = busy ? "بجهز الشرح..." : "اشرحلي";
}

/* ---------- الصورة ---------- */

function clearImage() {
  state.image = null;
  state.imageName = "";
  imageInput.value = "";
  thumbEl.removeAttribute("src");
  previewEl.hidden = true;
}

imageInput.addEventListener("change", () => {
  const file = imageInput.files && imageInput.files[0];
  if (!file) return;
  if (!file.type.startsWith("image/")) {
    setStatus("الملف ده مش صورة. ابعت PNG أو JPG.", true);
    clearImage();
    return;
  }
  if (file.size > state.maxImageMb * 1024 * 1024) {
    setStatus("الصورة كبيرة أوي. أقصى حجم " + state.maxImageMb + " ميجا.", true);
    clearImage();
    return;
  }
  const reader = new FileReader();
  reader.onload = () => {
    state.image = String(reader.result);
    state.imageName = file.name || "screenshot";
    thumbEl.src = state.image;
    previewEl.hidden = false;
    setStatus("الصورة اتضافت. دوس «اشرحلي».");
  };
  reader.onerror = () => setStatus("مش قادر أقرا الصورة. جرّب تبعتها تاني.", true);
  reader.readAsDataURL(file);
});

removeImageBtn.addEventListener("click", () => {
  clearImage();
  setStatus("");
});

/* ---------- الاتصال بالسيرفر ---------- */

async function readJson(response) {
  try {
    return await response.json();
  } catch (err) {
    return {};
  }
}

async function api(path, options = {}) {
  const response = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    credentials: "same-origin",
    ...options,
  });
  const data = await readJson(response);
  if (!response.ok) {
    const message = data.detail || "حصلت مشكلة غير متوقعة. جرّب تاني.";
    throw new Error(message);
  }
  return data;
}

async function send(mode) {
  if (state.busy) return;

  const text = codeEl.value.trim();
  if (!text && !state.image) {
    setStatus("اكتب الكود أو ارفع صورة الأول.", true);
    return;
  }
  if (text.length > state.maxChars) {
    setStatus("الكود طويل أوي. ابعت الجزء اللي فيه المشكلة بس.", true);
    return;
  }

  const shown = text || "";
  const imageNote = state.image ? "📷 " + state.imageName : "";
  addMessage("user", [shown, imageNote].filter(Boolean).join("\n"));

  const payload = { text, image: state.image, mode: mode || "auto" };

  setBusy(true);
  setStatus("");
  solutionBtn.hidden = true;
  const typing = addTyping();

  try {
    const data = await api("/api/explain", { method: "POST", body: JSON.stringify(payload) });
    removeTyping();
    addMessage("bot", data.reply, { label: data.stage === "solution" ? "الحل خطوة خطوة" : (data.stage === "lesson" ? "شرح الفصل" : "الغلط والفكرة") });
    if (data.stage === "hint") {
      solutionBtn.hidden = false;
    } else {
      solutionBtn.hidden = true;
    }
    clearImage();
  } catch (err) {
    removeTyping();
    addMessage("bot", err.message || "حصلت مشكلة. جرّب تاني.", { error: true });
    setStatus(err.message || "", true);
  } finally {
    setBusy(false);
    codeEl.focus();
  }
}

document.getElementById("composer").addEventListener("submit", (event) => {
  event.preventDefault();
  send("auto");
});

solutionBtn.addEventListener("click", () => {
  send("solution");
});

lessonBtn.addEventListener("click", () => {
  send("lesson");
});

codeEl.addEventListener("keydown", (event) => {
  if ((event.ctrlKey || event.metaKey) && event.key === "Enter") {
    event.preventDefault();
    send("auto");
  }
});

newSessionBtn.addEventListener("click", async () => {
  if (state.busy) return;
  try {
    await api("/api/reset", { method: "POST" });
    chatEl.querySelectorAll(".msg").forEach((node) => node.remove());
    codeEl.value = "";
    clearImage();
    solutionBtn.hidden = true;
    setStatus("جلسة جديدة جاهزة. ابدأ من الأول ✨");
    codeEl.focus();
  } catch (err) {
    setStatus(err.message || "مش قادر أبدأ جلسة جديدة.", true);
  }
});

/* ---------- أول ما الصفحة تفتح ---------- */

async function loadSession() {
  try {
    const data = await api("/api/session");
    if (data.limits) {
      state.maxImageMb = data.limits.max_image_mb || state.maxImageMb;
      state.maxChars = data.limits.max_input_chars || state.maxChars;
    }
    if (!data.configured) {
      bannerEl.hidden = false;
      bannerEl.className = "banner error";
      bannerEl.textContent =
        "المفتاح مش متظبط على السيرفر. حط GEMINI_API_KEY في ملف .env وشغّل التطبيق تاني، وبعد كده البوت هيشتغل.";
    }
    const history = data.history || [];
    history.forEach((turn) => {
      if (turn.role === "user") {
        addMessage("user", turn.text);
      } else {
        addMessage("bot", turn.text);
      }
    });
    if (history.length) {
      const lastBot = [...history].reverse().find((turn) => turn.role === "assistant");
      if (lastBot) solutionBtn.hidden = false;
    }
  } catch (err) {
    bannerEl.hidden = false;
    bannerEl.className = "banner error";
    bannerEl.textContent = "مش قادر أوصل للسيرفر دلوقتي. اتأكد إن التطبيق شغال وجرّب تحديث الصفحة.";
  }
}

loadSession();
