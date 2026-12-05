
// pwa-diagnostics.js
// Logs PWA lifecycle events for debugging purposes.

const log = (message, ...args) => {
  console.log(`[PWA Diagnostics] ${message}`, ...args);
};

if ('serviceWorker' in navigator) {
  navigator.serviceWorker.getRegistration().then(registration => {
    if (!registration) {
      log('No active service worker found.');
      return;
    }

    log('Service Worker Registration Found:', registration);

    // Log state of the current service worker
    if (registration.installing) {
      log('Service worker installing:', registration.installing);
    }
    if (registration.waiting) {
      log('Service worker waiting:', registration.waiting);
    }
    if (registration.active) {
      log('Service worker active:', registration.active);
    }

    // Log updates
    registration.addEventListener('updatefound', () => {
      log('A new service worker is being installed.', registration.installing);
    });
  });

  navigator.serviceWorker.addEventListener('controllerchange', () => {
    log('The page is now controlled by a new service worker.');
  });

  navigator.serviceWorker.addEventListener('message', event => {
    log('Received a message from service worker:', event.data);
  });
}
