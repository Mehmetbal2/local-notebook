import { onUnmounted, ref } from 'vue'

/** Below this width the project page shows one panel at a time. */
const NARROW_QUERY = '(max-width: 1023px)'

export function useNarrowScreen() {
  const media = window.matchMedia(NARROW_QUERY)
  const isNarrow = ref(media.matches)
  const update = () => { isNarrow.value = media.matches }
  media.addEventListener('change', update)
  onUnmounted(() => media.removeEventListener('change', update))
  return isNarrow
}
