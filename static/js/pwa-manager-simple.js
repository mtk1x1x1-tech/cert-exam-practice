
// pwa-manager-simple.js
// Registers the enhanced service worker.

window.addEventListener('load', () => {
  if ('serviceWorker' in navigator) {
    navigator.serviceWorker.register('/service-worker-enhanced.js')
      .then(registration => {
        console.log('[PWA Manager] Service Worker registered successfully:', registration);
      })
      .catch(error => {
        console.error('[PWA Manager] Service Worker registration failed:', error);
      });
  } else {
    console.warn('[PWA Manager] Service Worker is not supported in this browser.');
  }
});
