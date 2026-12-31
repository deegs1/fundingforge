# FundingForge website documentation

Plain HTML and CSS with one small script, and no build step. Merging to `main` publishes the site to fundingforge.co.

- **Pages:** `index.html`, `services.html`, `about.html`, and `thanks.html` (shown after the contact form is sent).
- **Styles:** `css/styles.css`. Colors follow the FundingForge Brand Guide: Flame Orange #f75b1d, Dark Orange #d94308, Medium Gray #a6a6a6 and white. Headings are Roboto Slab and text is Open Sans; both are in `fonts/`, with their licenses. Sections are separated by background color, not lines.
- **Scripts:** `js/site.js` plays the funder search on the home page. `js/motion.js` slides content in on scroll and counts up the funding total. Without scripts, or with reduced motion turned on, every page shows in full.
- **Images:** `img/flame.svg` (the flame from the logo), `img/favicon.png`, photos of Diego, and photos of Barbara Graham and Jon Saunders.
- **Contact form:** posts to [FormSubmit](https://formsubmit.co), which emails each message to diego@fundingforge.co. The first message sent from the live site triggers a confirmation email. Messages arrive only after the link in it is clicked.
