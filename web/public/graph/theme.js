"use strict";
const themeNames = {blue:"晴空蓝",aurora:"极光夜",apricot:"暖杏",pine:"松柏",iris:"雾紫"};
const themeKey = "pocket-raven-theme";
function displayTheme(value) {
  const name = Object.hasOwn(themeNames,value) ? value : "blue";
  document.documentElement.dataset.theme = name;
  const meta = document.querySelector('meta[name="theme-color"]');
  if (meta) meta.content = getComputedStyle(document.documentElement).getPropertyValue("--surface").trim();
}
let savedTheme;
try { savedTheme=localStorage.getItem(themeKey); } catch {}
displayTheme(savedTheme);
window.addEventListener("storage",event=>{
  if (event.key===themeKey || event.key===null) displayTheme(event.newValue);
});
