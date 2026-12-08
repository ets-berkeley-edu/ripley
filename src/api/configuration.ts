import utils from '@/api/api-utils'

export function setHypersleep(enabled: boolean) {
  return utils.post<{hypersleep: boolean}>('/api/config/hypersleep', {enabled}, true)
}
