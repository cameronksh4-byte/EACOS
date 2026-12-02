/** Tailwind build config. Only needed if you change templates:
 *  npx tailwindcss@3.4.17 -c frontend/tailwind.config.js -i frontend/tailwind.input.css -o frontend/static/app.css --minify
 */
module.exports = {
  content: ["./frontend/templates/**/*.html"],
  theme: { extend: { colors: { navy: "#14284b", sun: "#e9a320" } } },
  safelist: ["status-Active", "status-Submitted", "status-In-Progress"],
  plugins: [],
};
