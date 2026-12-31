import { sentenceLines } from '@/shared/ui/sentenceLines'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'
import { api } from '@/shared/api/client'
import { call, isNoReply } from '@/shared/api/error'
import type { Assignment, Receiver, ReceiverMessage } from '@/shared/api/types'
import { keys, refetch } from './keys'

const at = (assignment_id: string) => ({ params: { path: { assignment_id } } })

/** 답을 받으면 바로 보여 주고, 거절되면 남은 횟수나 바뀐 상태를 다시 조회한 뒤에 알린다. */
function useReceiptChange<T>(assignmentId: string, send: (input: T) => Promise<Assignment>, options: { again?: boolean; quiet?: boolean } = {}) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: send,
    retry: (count, error) => options.again === true && isNoReply(error) && count < 2,
    onSuccess: (assignment) => client.setQueryData(keys.assignment(assignmentId), assignment),
    onError: (error) => { if (!options.quiet) toast.error(sentenceLines(error.message)) },
    onSettled: () => refetch(client, 'assignments', 'requests', 'me'),
  })
}

/** A53 하차지 도착. 같은 요청을 다시 보내도 번호는 한 번만 나간다. */
export const useArrive = (id: string) =>
  useReceiptChange<void>(id, () => call<Assignment>(api.POST('/api/assignments/{assignment_id}/arrive/', at(id))), { again: true })

/** A54 번호 다시 보내기. 이전 번호는 쓸 수 없게 된다. */
export const useSendCode = (id: string) =>
  useReceiptChange<void>(id, () => call<Assignment>(api.POST('/api/assignments/{assignment_id}/receipt-code/send/', at(id))))

/** A55 맞으면 하차까지 완료된다. 답이 없을 때 저절로 다시 보내면 틀린 횟수가 늘 수 있어 다시 보내지 않는다. */
export const useVerifyCode = (id: string) =>
  useReceiptChange<string>(id, (code) =>
    call<Assignment>(api.POST('/api/assignments/{assignment_id}/receipt-code/verify/', { ...at(id), body: { code } })), { quiet: true })

/**
 * 번호를 받을 수 없을 때 사진(A16)을 먼저 올리고 승인을 요청한다(A56).
 * 승인 요청만 실패해 다시 보내도 submission_id가 같아 사진은 한 장만 남는다.
 */
export const useRequestApproval = (id: string) =>
  useReceiptChange<{ reason: string; photo: File | null; submission_id: string }>(id, async ({ reason, photo, submission_id }) => {
    if (photo) {
      const form = new FormData()
      form.set('image', await shrink(photo), 'photo.jpg')
      form.set('submission_id', submission_id)
      await call(api.POST('/api/assignments/{assignment_id}/proofs/', { ...at(id), body: { image: '' }, bodySerializer: () => form }))
    }
    return call<Assignment>(api.POST('/api/assignments/{assignment_id}/receipt-exception/', { ...at(id), body: { reason } }))
  }, { quiet: true })

/** A57 승인하면 하차가 완료된다. */
export const useDecideApproval = (id: string) =>
  useReceiptChange<{ status: 'APPROVED' | 'REJECTED'; reject_reason?: string }>(id, (body) =>
    call<Assignment>(api.POST('/api/assignments/{assignment_id}/receipt-exception/decide/', { ...at(id), body })))

/** A38 배차 당사자만 볼 수 있어 로그인 정보를 붙여 받아 온다. */
export const useProofPhoto = (assignment_id: string, proof_id: string) =>
  useQuery({
    queryKey: ['proof-photo', assignment_id, proof_id],
    queryFn: () =>
      call<Blob>(api.GET('/api/assignments/{assignment_id}/proofs/{proof_id}/', { params: { path: { assignment_id, proof_id } }, parseAs: 'blob' })),
    staleTime: Infinity,
  })

/** A52 받는 사람은 화주만 고친다. 도착한 뒤에 고치면 서버가 새 번호를 보내고 이전 번호를 막는다. */
export function useChangeReceiver(requestId: string) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (body: Receiver) => call(api.PUT('/api/requests/{request_id}/receiver/', { params: { path: { request_id: requestId } }, body })),
    onSettled: () => refetch(client, 'requests', 'assignments'),
  })
}

/** A58 시연용 받는 사람 휴대폰. 시연 서버가 아니면 404라서 처음 한 번만 물어보고, 펼친 동안에만 다시 조회한다. */
export const useReceiverMessages = (requestId: string, open: boolean) =>
  useQuery({
    queryKey: ['receiver-messages', requestId],
    queryFn: () => call<ReceiverMessage[]>(api.GET('/api/requests/{request_id}/receiver-messages/', { params: { path: { request_id: requestId } } })),
    refetchInterval: open ? 2_000 : false,
    staleTime: Infinity,
  })

/** 휴대폰 사진은 커서 전송 제한 시간(10초)을 넘기기 쉽다. 줄이지 못하는 기기에서는 원본을 보낸다. */
async function shrink(photo: File, side = 1600): Promise<Blob> {
  try {
    const image = await createImageBitmap(photo, { imageOrientation: 'from-image' })
    const scale = Math.min(1, side / Math.max(image.width, image.height))
    const canvas = document.createElement('canvas')
    canvas.width = Math.round(image.width * scale)
    canvas.height = Math.round(image.height * scale)
    canvas.getContext('2d')!.drawImage(image, 0, 0, canvas.width, canvas.height)
    return await new Promise<Blob>((resolve) => canvas.toBlob((blob) => resolve(blob ?? photo), 'image/jpeg', 0.85))
  } catch {
    return photo
  }
}
