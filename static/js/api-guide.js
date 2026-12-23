// API guide: fill this server's address into the examples, and wire the Copy buttons.

const httpScheme = location.protocol === "https:" ? "https" : "http";
const wsScheme = httpScheme === "https" ? "wss" : "ws";
document.querySelectorAll("#dev code").forEach((el) => {
  el.textContent = el.textContent
    .replaceAll("{{HOST}}", location.host)
    .replaceAll("{{HTTP}}", httpScheme)
    .replaceAll("{{WS}}", wsScheme);
});
document.querySelectorAll("#dev .copy").forEach((btn) => {
  btn.onclick = async () => {
    try {
      await navigator.clipboard.writeText(btn.nextElementSibling.textContent);
      btn.textContent = "Copied";
    } catch {
      btn.textContent = "Select & copy manually";
    }
    setTimeout(() => (btn.textContent = "Copy"), 1500);
  };
});
