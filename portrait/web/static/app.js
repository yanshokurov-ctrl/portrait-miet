// Небольшие улучшения интерфейса. Сайт работает и без JavaScript:
// все проверки (ровно 2 методики, длина пароля) повторяются на сервере.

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

  // Выбор методик: счётчик «Выбрано N из 2», лишние варианты блокируются
  var form = document.getElementById("methods-form");
  if (form) {
    var need = parseInt(form.dataset.need, 10);
    var boxes = form.querySelectorAll("input[type=checkbox]");
    var counter = document.getElementById("methods-counter");
    var submit = form.querySelector("button[type=submit]");
    function update() {
      var checked = form.querySelectorAll("input[type=checkbox]:checked").length;
      counter.textContent = "Выбрано " + checked + " из " + need;
      submit.disabled = checked !== need;
      boxes.forEach(function (box) { box.disabled = !box.checked && checked >= need; });
    }
    boxes.forEach(function (box) { box.addEventListener("change", update); });
    update();
  }
})();
