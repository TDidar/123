const state = {
  token: localStorage.getItem("timetrack_token"),
  user: null,
  activeTab: null,
};

const tabsByRole = {
  admin: [
    ["dashboard", "Dashboard"],
    ["employees", "Сотрудники"],
    ["activity", "Активность"],
    ["reports", "Отчеты"],
    ["settings", "Настройки"],
    ["profile", "Профиль"],
  ],
  employee: [
    ["home", "Главная"],
    ["activity", "Активность"],
    ["time", "Рабочее время"],
    ["reports", "Отчеты"],
    ["profile", "Профиль"],
  ],
};

const panels = {
  dashboard: "adminDashboard",
  home: "adminDashboard",
  employees: "employeesPanel",
  activity: "activityPanel",
  time: "timePanel",
  reports: "reportsPanel",
  settings: "settingsPanel",
  profile: "profilePanel",
};

const api = async (path, options = {}) => {
  const response = await fetch(`/api${path}`, {
    ...options,
    headers: {
      "Content-Type": "application/json",
      ...(state.token ? { Authorization: `Bearer ${state.token}` } : {}),
      ...(options.headers || {}),
    },
  });

  if (response.status === 401) {
    localStorage.removeItem("timetrack_token");
    state.token = null;
    showLogin();
    throw new Error("Требуется вход");
  }

  const contentType = response.headers.get("content-type") || "";
  const payload = contentType.includes("application/json") ? await response.json() : await response.text();

  if (!response.ok) {
    throw new Error(payload.error || "Ошибка запроса");
  }

  return payload;
};

const el = (id) => document.getElementById(id);

const toast = (message, isError = false) => {
  const node = el("toast");
  node.textContent = message;
  node.style.color = isError ? "#b42318" : "#0d5f58";
};

const showLogin = () => {
  el("loginView").classList.remove("hidden");
  el("appView").classList.add("hidden");
};

const showApp = () => {
  el("loginView").classList.add("hidden");
  el("appView").classList.remove("hidden");
};

const renderTabs = () => {
  const tabs = tabsByRole[state.user.role] || tabsByRole.employee;
  el("tabs").innerHTML = tabs
    .map(([id, label]) => `<button class="tab" data-tab="${id}" type="button">${label}</button>`)
    .join("");
};

const setPanel = async (tabId) => {
  state.activeTab = tabId;
  document.querySelectorAll(".panel").forEach((panel) => panel.classList.add("hidden"));
  document.querySelectorAll(".tab").forEach((tab) => tab.classList.toggle("active", tab.dataset.tab === tabId));
  el(panels[tabId]).classList.remove("hidden");
  const tabLabel = (tabsByRole[state.user.role].find(([id]) => id === tabId) || [tabId, tabId])[1];
  el("sectionTitle").textContent = tabLabel;
  el("sectionRole").textContent = state.user.role === "admin" ? "Администратор" : "Сотрудник";
  toast("");

  if (tabId === "dashboard" || tabId === "home") await loadDashboard();
  if (tabId === "employees") await loadEmployees();
  if (tabId === "activity") await loadActivity();
  if (tabId === "time") await loadTime();
  if (tabId === "reports") await loadReports();
  if (tabId === "settings") await loadSettings();
};

const boot = async () => {
  if (!state.token) {
    showLogin();
    return;
  }

  try {
    state.user = await api("/me");
    el("userName").textContent = state.user.full_name;
    el("userRole").textContent = state.user.role === "admin" ? "Администратор" : "Сотрудник";
    renderTabs();
    showApp();
    await setPanel(state.user.role === "admin" ? "dashboard" : "home");
  } catch (error) {
    showLogin();
  }
};

const loadDashboard = async () => {
  const data = await api("/dashboard");
  el("metricEmployees").textContent = data.employees;
  el("metricActive").textContent = data.active_today;
  el("metricHours").textContent = `${Math.round(data.work_minutes / 60)}ч`;
  el("metricIdle").textContent = `${data.idle_minutes}м`;
};

const loadEmployees = async () => {
  const rows = await api("/employees");
  el("employeesTable").innerHTML = rows
    .map(
      (employee) => `
        <tr>
          <td>${employee.full_name}</td>
          <td>${employee.personnel_number}</td>
          <td>${employee.department}</td>
          <td>${employee.position}</td>
          <td>${employee.status}</td>
          <td><button class="secondary" data-toggle-user="${employee.id}" type="button">${employee.status === "active" ? "Отключить" : "Включить"}</button></td>
        </tr>`,
    )
    .join("");
};

const loadActivity = async () => {
  const rows = await api("/activity");
  el("activityTable").innerHTML = rows
    .map(
      (row) => `
        <tr>
          <td>${row.created_at}</td>
          <td>${row.full_name}</td>
          <td>${row.activity_type}</td>
          <td>${row.app_name}</td>
          <td>${row.window_title}</td>
          <td>${row.url || ""}</td>
        </tr>`,
    )
    .join("");
};

const loadTime = async () => {
  const rows = await api("/work-sessions");
  el("timeTable").innerHTML = rows
    .map(
      (row) => `
        <tr>
          <td>${row.work_date}</td>
          <td>${row.started_at}</td>
          <td>${row.ended_at || ""}</td>
          <td>${row.minutes || 0}</td>
          <td>${row.status}</td>
        </tr>`,
    )
    .join("");
};

const loadReports = async () => {
  const rows = await api("/reports");
  el("reportsTable").innerHTML = rows
    .map(
      (row) => `
        <tr>
          <td>${row.work_date}</td>
          <td>${row.full_name}</td>
          <td>${row.work_minutes} мин</td>
          <td>${row.idle_minutes} мин</td>
          <td>${row.activity_count}</td>
        </tr>`,
    )
    .join("");
};

const loadSettings = async () => {
  const settings = await api("/settings");
  const form = el("settingsForm");
  form.idle_threshold_minutes.value = settings.idle_threshold_minutes;
  form.workday_start.value = settings.workday_start;
  form.workday_end.value = settings.workday_end;
};

el("loginForm").addEventListener("submit", async (event) => {
  event.preventDefault();
  el("loginMessage").textContent = "";
  try {
    const data = await api("/login", {
      method: "POST",
      body: JSON.stringify({
        login: el("loginInput").value,
        password: el("passwordInput").value,
      }),
    });
    state.token = data.token;
    localStorage.setItem("timetrack_token", state.token);
    await boot();
  } catch (error) {
    el("loginMessage").textContent = error.message;
  }
});

el("tabs").addEventListener("click", async (event) => {
  const button = event.target.closest("[data-tab]");
  if (button) await setPanel(button.dataset.tab);
});

el("logoutBtn").addEventListener("click", async () => {
  try {
    await api("/logout", { method: "POST" });
  } finally {
    localStorage.removeItem("timetrack_token");
    state.token = null;
    showLogin();
  }
});

el("employeeForm").addEventListener("submit", async (event) => {
  event.preventDefault();
  const payload = Object.fromEntries(new FormData(event.currentTarget));
  await api("/employees", { method: "POST", body: JSON.stringify(payload) });
  event.currentTarget.reset();
  toast("Сотрудник добавлен");
  await loadEmployees();
});

el("employeesTable").addEventListener("click", async (event) => {
  const button = event.target.closest("[data-toggle-user]");
  if (!button) return;
  await api(`/employees/${button.dataset.toggleUser}/toggle`, { method: "POST" });
  toast("Статус сотрудника изменен");
  await loadEmployees();
});

el("activityForm").addEventListener("submit", async (event) => {
  event.preventDefault();
  const payload = Object.fromEntries(new FormData(event.currentTarget));
  await api("/activity", { method: "POST", body: JSON.stringify(payload) });
  event.currentTarget.reset();
  toast("Активность записана в базу");
  await loadActivity();
  if (state.activeTab === "dashboard" || state.activeTab === "home") await loadDashboard();
});

el("startWorkBtn").addEventListener("click", async () => {
  await api("/work-sessions/start", { method: "POST" });
  toast("Рабочая сессия начата");
  await loadTime();
});

el("stopWorkBtn").addEventListener("click", async () => {
  await api("/work-sessions/stop", { method: "POST" });
  toast("Рабочая сессия завершена");
  await loadTime();
});

el("settingsForm").addEventListener("submit", async (event) => {
  event.preventDefault();
  const payload = Object.fromEntries(new FormData(event.currentTarget));
  await api("/settings", { method: "PUT", body: JSON.stringify(payload) });
  toast("Настройки сохранены");
});

el("passwordForm").addEventListener("submit", async (event) => {
  event.preventDefault();
  const payload = Object.fromEntries(new FormData(event.currentTarget));
  await api("/change-password", { method: "POST", body: JSON.stringify(payload) });
  event.currentTarget.reset();
  toast("Пароль изменен");
});

document.querySelectorAll("[data-export]").forEach((button) => {
  button.addEventListener("click", () => {
    window.location.href = `/api/reports/export?format=${button.dataset.export}&token=${encodeURIComponent(state.token)}`;
  });
});

setInterval(() => {
  el("clock").textContent = new Date().toLocaleString("ru-RU");
}, 1000);

boot();
