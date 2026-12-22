import { useSyncExternalStore } from 'react'
import { connection } from '@/shared/api/connection'

/** 연결이 끊긴 동안에는 서버의 상태를 바꾸는 버튼을 잠근다. */
export const useConnection = () => useSyncExternalStore(connection.subscribe, connection.get)
