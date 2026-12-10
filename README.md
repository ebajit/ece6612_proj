# What Do Shopping & Coupon Extensions Really Collect?
Coupon extensions can read every page you visit, but users only see a developer-written Chrome Web Store privacy label. We compare what five popular Manifest V3 shopping extensions are **permitted** to access, what their code **accesses**, what they **send**, and what they **disclose**.

## Extensions studied (26M+ users combined)

| Extension | Version | Business model |
|---|---|---|
| PayPal Honey | 19.8.0 | Affiliate commission |
| Capital One Shopping | 0.1.1404 | Affiliate + data |
| Rakuten | 26.22.0 | Affiliate cash back |
| RetailMeNot | 5.2.0 | Affiliate commission |
| Student Beans | 3.5.3 | Student verification |

## Method

1. **Static analysis:** what is permitted and accessed? Manifest parsing, a JavaScript code scan, and a permission-usage check.
2. **Dynamic analysis:** what is sent? A local HTTPS storefront seeded with synthetic canary values (email, address, card number, cookie), automated sessions in isolated Chromium profiles (install → idle → home → product → cart → checkout), and mitmproxy capture.
3. **Disclosure review:** what is disclosed? Each extension's Chrome Web Store label and privacy policy.
4. **Compare:** permitted vs. accessed vs. sent vs. disclosed. Every mismatch is a finding.
