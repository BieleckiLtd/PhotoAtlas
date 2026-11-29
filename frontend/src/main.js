import { mount } from 'svelte';
import { ext } from '@ext';
import App from './App.svelte';
import { lockViewport } from './lib/viewport.js';
import { initUpdater } from './lib/updater.svelte.js';
import './app.css';

lockViewport();
initUpdater();
const target = document.getElementById('app');
if (!ext.mountSpecialRoute?.(target)) {
  mount(App, { target });
}
