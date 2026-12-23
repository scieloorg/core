// Formulário de SciELOJournal: ao selecionar o periódico, preenche o ISSN
// SciELO e sugere o acrônimo; avisa se o acrônimo já existe na coleção.
// journal/collection usam wagtail-autocomplete (input hidden com JSON, sem
// evento "change"), por isso os valores são lidos por polling.
document.addEventListener("DOMContentLoaded", function () {
  var acron = document.getElementById("id_journal_acron");
  var issn = document.getElementById("id_issn_scielo");
  if (!acron) return;
  var path = window.location.pathname;
  var url = path.replace(/(add|edit\/[^/]+)\/?$/, "form-helper/");
  var editPk = (path.match(/edit\/(\d+)\/?$/) || [])[1] || "";
  var help = document.createElement("p");
  help.className = "help-block help-critical";
  acron.after(help);
  var last = {}, suggested = "";

  function pk(name) {
    var el = document.querySelector('input[type="hidden"][name="' + name + '"]');
    try { return String((JSON.parse(el.value) || {}).pk || ""); } catch (e) { return ""; }
  }

  function check(suggest) {
    var params = new URLSearchParams({
      journal: last.journal, collection: last.collection,
      acron: acron.value, exclude: editPk,
    });
    fetch(url + "?" + params).then(function (r) { return r.json(); }).then(function (data) {
      if (suggest && !editPk) issn.value = data.issn_scielo || "";
      if (suggest && data.suggested_acron && (!acron.value || acron.value === suggested)) {
        acron.value = suggested = data.suggested_acron;
        return check(false);
      }
      help.textContent = data.message;
    });
  }

  acron.addEventListener("change", function () { check(false); });

  setInterval(function () {
    var journal = pk("journal"), collection = pk("collection");
    var wrapper = document.querySelector('input[type="hidden"][name="collection"]');
    wrapper = wrapper && wrapper.closest(".w-field__wrapper");
    if (wrapper) wrapper.style.cssText = journal ? "" : "pointer-events:none;opacity:.5";
    if (journal === last.journal && collection === last.collection) return;
    var journalChanged = last.journal !== undefined && journal !== last.journal;
    last = { journal: journal, collection: collection };
    if (journal) check(journalChanged || !editPk);
  }, 500);
});
