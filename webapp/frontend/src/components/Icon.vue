<script setup lang="ts">
defineProps<{ name: string }>()

const paths: Record<string, string[]> = {
  folder: ['M20 20H4a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h5l2 2h9a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2Z'],
  arrow: ['M5 12h14', 'm12 5 7 7-7 7'],
  external: ['M7 17 17 7', 'M7 7h10v10'],
  upload: ['M12 16V3', 'm7 8 5-5 5 5', 'M4 16v4a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1v-4'],
  chevron: ['m6 9 6 6 6-6'],
  check: ['M22 11.1V12a10 10 0 1 1-5.93-9.14', 'm9 11 3 3L22 4'],
  plus: ['M12 5v14', 'M5 12h14'],
  download: ['M12 3v12', 'm7 10 5 5 5-5', 'M4 17v3a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1v-3'],
}
</script>

<template>
  <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false">
    <path v-for="(path, index) in paths[name] || []" :key="index" :d="path" />
  </svg>
</template>
