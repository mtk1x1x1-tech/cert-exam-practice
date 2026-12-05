
// pwa-install-prompt.js
// Handles the PWA installation prompt.

let deferredPrompt;
const installButton = document.createElement('button');
installButton.id = 'pwa-install-button';
installButton.textContent = '安裝應用程式';
installButton.style.display = 'none';
installButton.style.position = 'fixed';
installButton.style.bottom = '10px';
installButton.style.left = '50%';
installButton.style.transform = 'translateX(-50%)';
installButton.style.padding = '10px 20px';
installButton.style.border = 'none';
installButton.style.borderRadius = '5px';
installButton.style.background = '#007bff';
installButton.style.color = 'white';
installButton.style.cursor = 'pointer';
installButton.style.zIndex = '10000';

document.body.appendChild(installButton);

window.addEventListener('beforeinstallprompt', (e) => {
  // Prevent the mini-infobar from appearing on mobile
  e.preventDefault();
  // Stash the event so it can be triggered later.
  deferredPrompt = e;
  // Update UI to notify the user they can install the PWA
  installButton.style.display = 'block';
  console.log('[PWA Install] `beforeinstallprompt` event was fired.');
});

installButton.addEventListener('click', (e) => {
  // hide our user interface that shows our A2HS button
  installButton.style.display = 'none';
  // Show the prompt
  if (deferredPrompt) {
    deferredPrompt.prompt();
    // Wait for the user to respond to the prompt
    deferredPrompt.userChoice.then((choiceResult) => {
      if (choiceResult.outcome === 'accepted') {
        console.log('[PWA Install] User accepted the A2HS prompt');
      } else {
        console.log('[PWA Install] User dismissed the A2HS prompt');
      }
      deferredPrompt = null;
    });
  }
});

window.addEventListener('appinstalled', (evt) => {
  console.log('[PWA Install] App was successfully installed.');
  installButton.style.display = 'none';
});
