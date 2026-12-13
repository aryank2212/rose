const $ = (id) => document.getElementById(id);
chrome.storage.local.get({ code: "", port: 8766 }).then((s) => { $("code").value = s.code; $("port").value = s.port; });
$("save").onclick = async () => {
  await chrome.storage.local.set({ code: $("code").value.trim(), port: Number($("port").value) || 8766 });
  $("status").textContent = "Saved. Rose will connect in a few seconds.";
};
