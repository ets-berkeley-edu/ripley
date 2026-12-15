import utils from '@/api/api-utils'
import {KalturaRetentionStatusPage} from '@/lib/types'

export function getKalturaRetentionStatus(offset: number, limit: number, sort: string, direction: string) {
  return utils.get<KalturaRetentionStatusPage>(
    `/api/kaltura/retention_status?offset=${offset}&limit=${limit}&sort=${sort}&direction=${direction}`
  )
}
