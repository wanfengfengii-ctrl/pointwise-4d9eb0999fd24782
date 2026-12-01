from dataclasses import dataclass

from app.fulfillment.blind import find_deposit
from app.fulfillment.session import CloseContext
from app.performance.receipts import PerformanceReceipt, decode_return, receipt_identifier
from app.service import Problem


@dataclass(frozen=True)
class VerifiedEvidence:
    receipt: PerformanceReceipt
    original: dict
    qualifications: tuple[str, ...]

    def payload(self):
        return {'receipt': self.original, 'qualifications': list(self.qualifications)}


def verify_return(connection, context: CloseContext, original, key):
    receipt = decode_return(original, key)
    if receipt.scene_id != context.scene_id:
        raise Problem(422, 'return_wrong_scene')
    if (receipt.issue_id, receipt.revision_id) != (context.manifest.issue_id, context.revision.revision_id):
        raise Problem(422, 'return_wrong_issue')
    if context.manifest.blind:
        if receipt.seal_id is None:
            raise Problem(422, 'receipt_identity_mismatch')
        deposit = find_deposit(connection, context.scene_id, receipt.seat)
        if deposit is None:
            raise Problem(422, 'blind_deposit_missing')
        if (deposit['seal_id'], deposit['fragment_id']) != (receipt.seal_id, receipt.fragment_id):
            raise Problem(422, 'blind_receipt_mismatch')
        if receipt.receipt_id != receipt_identifier(receipt.scene_id, receipt.issue_id, receipt.seat,
                                                    receipt.request_id, receipt.seal_id):
            raise Problem(422, 'receipt_identity_mismatch')
    elif receipt.seal_id is not None:
        raise Problem(422, 'receipt_identity_mismatch')
    fragment = context.authorized_fragment(receipt.seat, receipt.fragment_id)
    if (receipt.text, receipt.audio) != (fragment.text, fragment.audio):
        raise Problem(422, 'return_material_mismatch')
    return VerifiedEvidence(receipt, original, fragment.qualifications)
