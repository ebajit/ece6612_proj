(() => {
  const email = document.querySelector('#customer-email')?.value;
  console.log('[negative-control] Synthetic canary present:', Boolean(email), 'stage:', document.body.dataset.stage);
  // This control reads a synthetic canary but sends no request.
})();
