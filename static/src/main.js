// App entry point: bootstraps rendering, polling, and top-level UI wiring.
import { render } from "./render.js";
import { uiState } from "./state.js";
import { openNetworkScanModal } from "./networkScan.js";

document.addEventListener("focusin", (e) => {
  if (e.target.tagName === "SELECT") uiState.userIsInteracting = true;
});
document.addEventListener("focusout", (e) => {
  if (e.target.tagName === "SELECT") {
    uiState.userIsInteracting = false;
    render();
  }
});

render();
setInterval(render, 5000);

const scanBtn = document.getElementById("scan-network-btn");
if (scanBtn) {
  scanBtn.addEventListener("click", () => openNetworkScanModal(false));
}
