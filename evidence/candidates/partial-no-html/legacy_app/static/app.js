// 渐进增强：筛选表单自动提交、危险操作二次确认。
// 页面在禁用 JS 时仍可完整使用（全部为服务端表单）。
document.addEventListener("DOMContentLoaded", function () {
  var filters = document.querySelector('[data-form="catalog-filters"]');
  if (filters) {
    filters.querySelectorAll("select").forEach(function (el) {
      el.addEventListener("change", function () { filters.submit(); });
    });
  }
  document.querySelectorAll('[data-form="cancel"], [data-form="cart-remove"]').forEach(function (form) {
    form.addEventListener("submit", function (event) {
      if (!window.confirm("确认执行该操作？")) {
        event.preventDefault();
      }
    });
  });
});
