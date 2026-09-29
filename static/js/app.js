/* JavaScript vanilla : uniquement du confort d'usage.
   La sécurité et la validation restent 100 % côté serveur. */
(function () {
  'use strict';

  /* --- Menu mobile ------------------------------------------------------- */
  function initNavToggle() {
    var toggle = document.querySelector('[data-nav-toggle]');
    var links = document.getElementById('nav-links');
    if (!toggle || !links) return;

    toggle.addEventListener('click', function () {
      var open = links.classList.toggle('is-open');
      toggle.setAttribute('aria-expanded', open ? 'true' : 'false');
    });
  }

  /* --- Confirmation avant suppression ------------------------------------ */
  function initConfirmForms() {
    document.querySelectorAll('form[data-confirm]').forEach(function (form) {
      form.addEventListener('submit', function (event) {
        if (!window.confirm(form.getAttribute('data-confirm'))) {
          event.preventDefault();
        }
      });
    });
  }

  /* --- Total du formulaire d'évaluation (affichage uniquement) ----------- */
  function initEvaluateForm() {
    var form = document.getElementById('evaluate-form');
    if (!form) return;

    var output = document.getElementById('total-value');
    var inputs = Array.prototype.slice.call(
      form.querySelectorAll('input[type="number"][data-max]')
    );

    function clamp(input) {
      var max = parseInt(input.getAttribute('data-max'), 10) || 0;
      var value = parseInt(input.value, 10);
      var invalid = false;

      if (isNaN(value)) {
        value = 0;
      } else if (value < 0) {
        value = 0;
        invalid = true;
      } else if (value > max) {
        value = max;
        invalid = true;
      }
      input.classList.toggle('is-invalid', invalid);
      return value;
    }

    function refresh() {
      var total = inputs.reduce(function (sum, input) {
        return sum + clamp(input);
      }, 0);
      if (output) output.textContent = total;
    }

    inputs.forEach(function (input) {
      input.addEventListener('input', refresh);
      input.addEventListener('blur', function () {
        input.value = clamp(input);
        refresh();
      });
    });

    refresh();
  }

  document.addEventListener('DOMContentLoaded', function () {
    initNavToggle();
    initConfirmForms();
    initEvaluateForm();
  });
})();
