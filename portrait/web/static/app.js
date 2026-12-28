// Небольшие улучшения интерфейса. Сайт работает и без JavaScript:
// все проверки (методики, длина пароля) повторяются на сервере.

(function () {
  // Переключатель темы полей: светлая / тёмная, выбор запоминается в браузере
  var button = document.getElementById("theme-toggle");
  function label() {
    var dark = document.documentElement.dataset.theme === "dark";
    if (button) button.textContent = dark ? "Светлые поля" : "Тёмные поля";
  }
  if (button) {
    button.addEventListener("click", function () {
      var next = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
      document.documentElement.dataset.theme = next;
      try { localStorage.setItem("theme", next); } catch (e) {}
      label();
    });
  }
  label();

  // Подтверждение опасных действий (удаление пользователя)
  document.querySelectorAll("form[data-confirm]").forEach(function (f) {
    f.addEventListener("submit", function (event) {
      if (!window.confirm(f.dataset.confirm)) event.preventDefault();
    });
  });

  // Показ пароля пользователя в панели администратора: точки ⇄ текст (изменить нельзя — поле readonly)
  document.querySelectorAll("button.reveal").forEach(function (btn) {
    btn.addEventListener("click", function () {
      var field = btn.previousElementSibling;
      var show = field.type === "password";
      field.type = show ? "text" : "password";
      btn.setAttribute("aria-pressed", show ? "true" : "false");
      btn.title = show ? "Скрыть пароль" : "Показать пароль";
    });
  });

  // Методики в панели администратора: счётчик «выбрано N» у каждой группы флажков
  document.querySelectorAll("[data-counter]").forEach(function (counter) {
    var form = counter.closest("form");
    var boxes = form.querySelectorAll("input[name=method_id]");
    function update() {
      var checked = form.querySelectorAll("input[name=method_id]:checked").length;
      counter.textContent = "выбрано " + checked + " из " + boxes.length;
    }
    boxes.forEach(function (box) { box.addEventListener("change", update); });
    form.addEventListener("methods-changed", update);
    update();
  });

  // «Назначить методики»: при выборе другого пользователя отмечаются его текущие методики
  var assignLogin = document.getElementById("assign-login");
  if (assignLogin) {
    assignLogin.addEventListener("change", function () {
      var option = assignLogin.options[assignLogin.selectedIndex];
      var ids = (option.dataset.methods || "").split(" ");
      var form = assignLogin.form;
      form.querySelectorAll("input[name=method_id]").forEach(function (box) {
        box.checked = ids.indexOf(box.value) !== -1;
      });
      form.dispatchEvent(new Event("methods-changed"));
    });
  }
})();
