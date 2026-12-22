"""Chain-block epoch boundaries for the Orbital subnet."""

from dataclasses import dataclass


@dataclass(frozen=True)
class EpochSchedule:
    blocks_per_epoch: int
    commit_blocks: int
    reveal_blocks: int

    def __post_init__(self):
        values = (self.blocks_per_epoch, self.commit_blocks, self.reveal_blocks)
        if any(type(value) is not int or value <= 0 for value in values):
            raise ValueError("epoch periods must be positive integers")
        if self.commit_blocks + self.reveal_blocks >= self.blocks_per_epoch:
            raise ValueError("epoch must leave a future observation window")

    def at(self, block: int):
        if type(block) is not int or block < 0:
            raise ValueError("invalid chain block")
        epoch, offset = divmod(block, self.blocks_per_epoch)
        reveal_offset = self.blocks_per_epoch - self.reveal_blocks
        if offset < self.commit_blocks:
            phase = "commit"
        elif offset < reveal_offset:
            phase = "observe"
        else:
            phase = "reveal"
        start = epoch * self.blocks_per_epoch
        return {"epoch": epoch, "phase": phase, "block": block,
                "commit_start": start, "commit_end": start + self.commit_blocks - 1,
                "reveal_start": start + reveal_offset,
                "reveal_end": start + self.blocks_per_epoch - 1,
                "observe_start": start + self.commit_blocks,
                "observe_end": start + reveal_offset - 1}
