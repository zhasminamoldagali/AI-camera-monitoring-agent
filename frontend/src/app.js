// Chat page: keeps the conversation in localStorage and talks to the backend at /api/chat.
const STORAGE_KEY = "camera-agent-chat";

const messagesEl = document.getElementById("messages");
const emptyEl = document.getElementById("empty");
const form = document.getElementById("chat-form");
const input = document.getElementById("question");
const sendButton = document.getElementById("send");
const newChatButton = document.getElementById("new-chat");

// messages: what the user sees; history: agent context returned by the backend.
let state = { messages: [], history: [] };
let busy = false;

function loadState() {
  try {
    const saved = JSON.parse(localStorage.getItem(STORAGE_KEY));
    if (saved && Array.isArray(saved.messages) && Array.isArray(saved.history)) state = saved;
  } catch {
    state = { messages: [], history: [] };
  }
}

function saveState() {
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(state));
  } catch {
    // Storage may be unavailable (private mode); the chat still works until reload.
  }
}

function escapeHtml(text) {
  return text.replace(/[&<>"']/g, (ch) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[ch]);
}

// Minimal Markdown: paragraphs, "- " / "1. " lists, **bold**, `code`.
function renderMarkdown(text) {
  const inline = (line) =>
    escapeHtml(line).replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>").replace(/`([^`]+)`/g, "<code>$1</code>");
  const html = [];
  let list = null;
  for (const raw of text.split("\n")) {
    const line = raw.trim();
    const item = line.match(/^(?:[-*•]|\d+[.)])\s+(.*)$/);
    if (item) {
      if (!list) { list = []; html.push(list); }
      list.push(`<li>${inline(item[1])}</li>`);
      continue;
    }
    list = null;
    if (line) html.push(`<p>${inline(line)}</p>`);
  }
  return html.map((part) => (Array.isArray(part) ? `<ul>${part.join("")}</ul>` : part)).join("");
}

function addBubble(message) {
  const bubble = document.createElement("div");
  bubble.className = `message ${message.role}`;
  if (message.role === "agent") {
    bubble.innerHTML = renderMarkdown(message.text);
    if (message.toolCalls && message.toolCalls.length) {
      const details = document.createElement("details");
      details.className = "tools";
      details.innerHTML = `<summary>Вызовы инструментов (${message.toolCalls.length})</summary>`;
      for (const call of message.toolCalls) {
        const code = document.createElement("code");
        code.textContent = `${call.name}(${call.args})`;
        details.appendChild(code);
      }
      bubble.appendChild(details);
    }
  } else {
    bubble.textContent = message.text;
  }
  messagesEl.appendChild(bubble);
  return bubble;
}

function render() {
  messagesEl.querySelectorAll(".message").forEach((el) => el.remove());
  emptyEl.hidden = state.messages.length > 0;
  state.messages.forEach(addBubble);
  messagesEl.scrollTop = messagesEl.scrollHeight;
}

function setBusy(value) {
  busy = value;
  sendButton.disabled = value;
  newChatButton.disabled = value;
}

function showThinking() {
  const el = document.createElement("div");
  el.className = "message agent thinking";
  el.innerHTML = '<span class="dots"><span></span><span></span><span></span></span> Агент отвечает…';
  messagesEl.appendChild(el);
  messagesEl.scrollTop = messagesEl.scrollHeight;
  return el;
}

function showError(text, question) {
  const el = document.createElement("div");
  el.className = "message error";
  el.textContent = text;
  const retry = document.createElement("button");
  retry.type = "button";
  retry.className = "retry";
  retry.textContent = "Повторить";
  retry.addEventListener("click", () => {
    el.remove();
    ask(question, { retry: true });
  });
  el.appendChild(document.createElement("br"));
  el.appendChild(retry);
  messagesEl.appendChild(el);
  messagesEl.scrollTop = messagesEl.scrollHeight;
}

async function ask(question, { retry = false } = {}) {
  if (busy) return;
  setBusy(true);
  if (!retry) {
    state.messages.push({ role: "user", text: question });
    saveState();
    emptyEl.hidden = true;
    addBubble(state.messages[state.messages.length - 1]);
  }
  const thinking = showThinking();
  try {
    const response = await fetch("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ question, history: state.history }),
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      const detail = typeof data.detail === "string" ? data.detail : `Ошибка сервера (${response.status}).`;
      throw new Error(detail);
    }
    const message = { role: "agent", text: data.answer, toolCalls: data.tool_calls || [] };
    state.messages.push(message);
    state.history = data.history;
    saveState();
    thinking.remove();
    addBubble(message);
    messagesEl.scrollTop = messagesEl.scrollHeight;
  } catch (error) {
    thinking.remove();
    const text = error instanceof TypeError ? "Не удалось связаться с сервером." : error.message;
    showError(text, question);
  } finally {
    setBusy(false);
    input.focus();
  }
}

form.addEventListener("submit", (event) => {
  event.preventDefault();
  const question = input.value.trim();
  if (!question || busy) return;
  input.value = "";
  input.style.height = "";
  ask(question);
});

// Enter sends, Shift+Enter adds a new line.
input.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey) {
    event.preventDefault();
    form.requestSubmit();
  }
});

input.addEventListener("input", () => {
  input.style.height = "auto";
  input.style.height = `${input.scrollHeight}px`;
});

newChatButton.addEventListener("click", () => {
  state = { messages: [], history: [] };
  saveState();
  render();
  input.focus();
});

loadState();
render();
input.focus();
