import './style.css';
import { createApp } from 'vue';
import App from './App.vue';
import { restoreSession } from './store/appStore';
import { installWebBuildListeners } from './webBuild';

installWebBuildListeners();
createApp(App).mount('#app');
restoreSession();
