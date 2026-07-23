const bridge = window.AstrBotPluginPage;
await bridge.ready();

const state = {
  data: null,
  platform: "all",
  query: "",
  sort: "likes_desc",
  busy: "",
};

const $ = (selector) => document.querySelector(selector);
const escapeHtml = (value) =>
  String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");

function showNotice(message = "") {
  const notice = $("#notice");
  notice.textContent = message;
  notice.classList.toggle("hidden", !message);
}

async function copyText(value) {
  if (navigator.clipboard?.writeText) {
    try {
      await navigator.clipboard.writeText(value);
      return;
    } catch {
      // Restricted plugin iframes may deny Clipboard API access.
    }
  }
  const textarea = document.createElement("textarea");
  textarea.value = value;
  textarea.style.position = "fixed";
  textarea.style.opacity = "0";
  document.body.appendChild(textarea);
  textarea.select();
  const copied = document.execCommand("copy");
  textarea.remove();
  if (!copied) throw new Error("浏览器拒绝访问剪贴板");
}

function publishTimestamp(value) {
  if (!value) return 0;
  if (/^\d{10,13}$/.test(String(value))) {
    const numeric = Number(value);
    return String(value).length === 13 ? numeric : numeric * 1000;
  }
  const parsed = Date.parse(String(value).replace(" ", "T"));
  return Number.isNaN(parsed) ? 0 : parsed;
}

function filteredItems() {
  const query = state.query.trim().toLowerCase();
  const items = (state.data?.items ?? []).filter((item) => {
      if (state.platform !== "all" && item.platform !== state.platform) return false;
      if (!query) return true;
      return [item.title, item.author, item.description, item.platform_label]
        .join(" ")
        .toLowerCase()
        .includes(query);
    });
  return items.sort((left, right) => {
    if (state.sort === "date_desc") {
      return publishTimestamp(right.publish_time) - publishTimestamp(left.publish_time);
    }
    if (state.sort === "date_asc") {
      return publishTimestamp(left.publish_time) - publishTimestamp(right.publish_time);
    }
    return Number(right.like_count || 0) - Number(left.like_count || 0);
  });
}

function renderPlatforms() {
  const platforms = state.data?.platforms ?? [];
  const filterButtons = [
    `<button class="chip ${state.platform === "all" ? "active" : ""}" data-filter="all">全部</button>`,
    ...platforms.map(
      (platform) =>
        `<button class="chip ${state.platform === platform.code ? "active" : ""}" data-filter="${escapeHtml(platform.code)}">${escapeHtml(platform.label)}</button>`,
    ),
  ].join("");

  const pullButtons = platforms
    .filter((platform) => platform.keyword)
    .map(
      (platform) =>
        `<button class="pull" data-pull="${escapeHtml(platform.code)}" ${state.busy ? "disabled" : ""}>拉取 ${escapeHtml(platform.label)}</button>`,
    )
    .join("");
  $("#platforms").innerHTML =
    `<div class="platform-group">${filterButtons}</div><div class="platform-group">${pullButtons}</div>`;
}

function renderList() {
  const items = filteredItems();
  $("#summary").textContent =
    `${state.data?.date ?? "今日"} · 共 ${state.data?.items?.length ?? 0} 条 · ${state.data?.target_configured ? "QQ 已绑定" : "QQ 未绑定"}`;
  $("#empty").classList.toggle("hidden", items.length !== 0);
  $("#list").innerHTML = items
    .map((item) => {
      const cover = item.cover_url
        ? `<img class="cover" src="${escapeHtml(item.cover_url)}" alt="" loading="lazy" referrerpolicy="no-referrer" />`
        : `<div class="cover fallback">NO COVER</div>`;
      return `
        <article class="card">
          ${cover}
          <div>
            <div class="meta">
              <span class="badge">${escapeHtml(item.platform_label)}</span>
              <span>${escapeHtml(item.author || "未知作者")}</span>
              <span>${escapeHtml(item.publish_time || "")}</span>
            </div>
            <h2 class="title">${escapeHtml(item.title || "无标题")}</h2>
            <p class="desc">${escapeHtml(item.description || "")}</p>
          </div>
          <div class="actions">
            <span class="likes">♥ ${Number(item.like_count || 0).toLocaleString()}</span>
            ${item.sent ? '<span class="sent">已推送</span>' : ""}
            <div class="action-buttons">
              <button class="copy-link" data-copy-url="${escapeHtml(item.url || "")}" ${!item.url || state.busy ? "disabled" : ""}>复制链接</button>
              <button class="push" data-platform="${escapeHtml(item.platform)}" data-work-id="${escapeHtml(item.work_id)}" ${state.busy ? "disabled" : ""}>${item.sent ? "再次推送" : "推送"}</button>
            </div>
          </div>
        </article>`;
    })
    .join("");
}

function render() {
  renderPlatforms();
  renderList();
}

async function load() {
  state.busy = "load";
  showNotice("");
  try {
    state.data = await bridge.apiGet("daily");
  } catch (error) {
    showNotice(error.message || "读取今日作品失败");
  } finally {
    state.busy = "";
    render();
  }
}

document.addEventListener("click", async (event) => {
  const filter = event.target.closest("[data-filter]");
  if (filter) {
    state.platform = filter.dataset.filter;
    render();
    return;
  }

  const pull = event.target.closest("[data-pull]");
  if (pull) {
    state.busy = `pull:${pull.dataset.pull}`;
    showNotice("正在从 RedFox 拉取数据...");
    render();
    try {
      const result = await bridge.apiPost("refresh", { platform: pull.dataset.pull });
      state.data = result.daily;
      showNotice(`拉取完成，本次返回 ${result.count} 条。`);
    } catch (error) {
      showNotice(error.message || "拉取失败");
    } finally {
      state.busy = "";
      render();
    }
    return;
  }

  const copy = event.target.closest("[data-copy-url]");
  if (copy) {
    const url = copy.dataset.copyUrl;
    if (!url) return;
    try {
      await copyText(url);
      showNotice("作品链接已复制。");
    } catch (error) {
      showNotice(error.message || "复制链接失败");
    }
    return;
  }

  const push = event.target.closest("[data-work-id]");
  if (push) {
    state.busy = `push:${push.dataset.workId}`;
    showNotice("正在推送到 QQ...");
    render();
    try {
      const result = await bridge.apiPost("push", {
        platform: push.dataset.platform,
        work_id: push.dataset.workId,
      });
      state.data = result.daily;
      showNotice("推送成功。");
    } catch (error) {
      showNotice(error.message || "推送失败");
    } finally {
      state.busy = "";
      render();
    }
  }
});

$("#query").addEventListener("input", (event) => {
  state.query = event.target.value;
  renderList();
});
$("#sort").addEventListener("change", (event) => {
  state.sort = event.target.value;
  renderList();
});
$("#reload").addEventListener("click", load);

await load();
