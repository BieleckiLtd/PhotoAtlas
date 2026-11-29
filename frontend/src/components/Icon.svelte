<script>
  let { name, size = 22, stroke = 1.8 } = $props();

  const paths = {
    map: 'M9 4 3.5 6v14L9 18l6 2 5.5-2V4L15 6 9 4Zm0 0v14m6-12v14',
    photos: 'M4 4h7v7H4zM13 4h7v7h-7zM4 13h7v7H4zM13 13h7v7h-7z',
    search: 'M10.5 4a6.5 6.5 0 1 0 0 13 6.5 6.5 0 0 0 0-13Zm4.8 11.3L20 20',
    close: 'M6 6l12 12M18 6 6 18',
    info: 'M12 3.5a8.5 8.5 0 1 0 0 17 8.5 8.5 0 0 0 0-17ZM12 11v5.5M12 7.6v.1',
    download: 'M12 4v11m0 0-4.5-4.5M12 15l4.5-4.5M5 19.5h14',
    left: 'M15 5l-7 7 7 7',
    right: 'M9 5l7 7-7 7',
    play: 'M8 5.5v13l10.5-6.5L8 5.5Z',
    live: 'M12 9.5a2.5 2.5 0 1 0 0 5 2.5 2.5 0 0 0 0-5ZM12 6a6 6 0 1 0 0 12 6 6 0 0 0 0-12ZM12 2.8v.1M12 21.1v.1M2.8 12h.1M21.1 12h.1M5.5 5.5h.1M18.4 5.5h.1M5.5 18.5h.1M18.4 18.5h.1',
    more: 'M5.5 12h.1M12 12h.1M18.5 12h.1',
    refresh: 'M19.5 12a7.5 7.5 0 1 1-2.2-5.3M19.5 4.5v4h-4',
    logout: 'M14 4h4.5A1.5 1.5 0 0 1 20 5.5v13a1.5 1.5 0 0 1-1.5 1.5H14M10 16l-4-4 4-4M6 12h9',
    pin: 'M12 21s-6.5-6.2-6.5-11.2a6.5 6.5 0 0 1 13 0C18.5 14.8 12 21 12 21Zm0-13.7a2.5 2.5 0 1 0 0 5 2.5 2.5 0 0 0 0-5Z',
    fit: 'M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5',
    unfullscreen: 'M9 4v5H4M15 4v5h5M9 20v-5H4M15 20v-5h5',
    plus: 'M12 5v14M5 12h14',
    share: 'M12 3.5v11.5M8 7.2l4-3.7 4 3.7M8.5 10H6v10.5h12V10h-2.5',
    chevron: 'M10 6l6 6-6 6',
    pause: 'M7 5h3.6v14H7zM13.4 5H17v14h-3.6z',
    speaker: 'M4 9.5h3.5L12 5.5v13l-4.5-4H4zM15.5 9.2a4 4 0 0 1 0 5.6M18.2 6.6a7.6 7.6 0 0 1 0 10.8',
    mute: 'M4 9.5h3.5L12 5.5v13l-4.5-4H4zM16 9.5l5 5M21 9.5l-5 5',
    minus: 'M5 12h14',
    expand: 'M7 14l5-5 5 5',
    collapse: 'M7 10l5 5 5-5',
    calendar: 'M4.5 6.5h15v13h-15zM4.5 10.5h15M8.5 4v4M15.5 4v4',
    text: 'M5 6.5V5h14v1.5M12 5v14M9.5 19h5',
    folder: 'M3.5 7.5V18a1 1 0 0 0 1 1h15a1 1 0 0 0 1-1V9a1 1 0 0 0-1-1h-8l-2-2.5h-5a1 1 0 0 0-1 1Z',
    camera: 'M4 8.5h3.5L9 6h6l1.5 2.5H20v10H4zM12 10.5a3 3 0 1 0 0 6 3 3 0 0 0 0-6Z',
    check: 'M5 12.5l4.5 4.5L19 7.5',
    link: 'M10 14a4 4 0 0 0 5.66 0l3-3a4 4 0 0 0-5.66-5.66l-1.2 1.2M14 10a4 4 0 0 0-5.66 0l-3 3a4 4 0 0 0 5.66 5.66l1.2-1.2',
    lock: 'M6 10.5h12v9.5H6zM8.5 10.5V8a3.5 3.5 0 0 1 7 0v2.5',
    globe: 'M12 3.5a8.5 8.5 0 1 0 0 17 8.5 8.5 0 0 0 0-17ZM3.5 12h17M12 3.5c2.3 2.4 3.4 5.2 3.4 8.5s-1.1 6.1-3.4 8.5c-2.3-2.4-3.4-5.2-3.4-8.5s1.1-6.1 3.4-8.5Z',
    people: 'M9 11a3.25 3.25 0 1 0 0-6.5A3.25 3.25 0 0 0 9 11ZM3.5 19.5c.4-3.2 2.6-5.5 5.5-5.5s5.1 2.3 5.5 5.5M16 11a2.75 2.75 0 1 0 0-5.5M17.5 14.2c1.8.6 2.9 2.6 3.1 5.3',
    trash: 'M4.5 6.5h15M9.5 6.5V4.5h5v2M6.5 6.5l1 13h9l1-13M10 10v6.5M14 10v6.5',
    copy: 'M9 9h10.5v10.5H9zM15 9V4.5H4.5V15H9',
  };
</script>

<svg
  width={size}
  height={size}
  viewBox="0 0 24 24"
  fill="none"
  stroke="currentColor"
  stroke-width={stroke}
  stroke-linecap="round"
  stroke-linejoin="round"
  aria-hidden="true"
>
  {#if name === 'play' || name === 'pause'}
    <path d={paths[name]} fill="currentColor" stroke="none" />
  {:else}
    <path d={paths[name]} />
  {/if}
</svg>
