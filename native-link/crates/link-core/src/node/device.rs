//! In-memory packet device connecting the WireGuard tunnel to smoltcp.

use std::collections::VecDeque;

use smoltcp::phy::{self, Checksum, ChecksumCapabilities, DeviceCapabilities, Medium};
use smoltcp::time::Instant;

/// Packets waiting to leave through the tunnel are dropped beyond this depth.
const MAX_QUEUED: usize = 4096;
/// Pooled packet buffers retained between frames to avoid per-packet heap allocations.
const MAX_POOLED: usize = 256;
const MAX_POOLED_CAPACITY: usize = 2048;

pub struct QueueDevice {
    pub rx: VecDeque<Vec<u8>>,
    pub tx: VecDeque<Vec<u8>>,
    rx_pool: Vec<Vec<u8>>,
    tx_pool: Vec<Vec<u8>>,
    mtu: usize,
}

impl QueueDevice {
    pub fn new(mtu: usize) -> Self {
        QueueDevice {
            rx: VecDeque::new(),
            tx: VecDeque::new(),
            rx_pool: Vec::with_capacity(64),
            tx_pool: Vec::with_capacity(64),
            mtu,
        }
    }

    pub fn push_rx(&mut self, packet: &[u8]) {
        let mut buf = self.rx_pool.pop().unwrap_or_else(|| Vec::with_capacity(packet.len().max(1280)));
        buf.clear();
        buf.extend_from_slice(packet);
        self.rx.push_back(buf);
    }

    pub fn recycle(&mut self, mut buf: Vec<u8>) {
        if self.tx_pool.len() < MAX_POOLED && buf.capacity() <= MAX_POOLED_CAPACITY {
            buf.clear();
            self.tx_pool.push(buf);
        }
    }
}

pub struct RxToken<'a>(Vec<u8>, &'a mut Vec<Vec<u8>>);
pub struct TxToken<'a>(&'a mut VecDeque<Vec<u8>>, &'a mut Vec<Vec<u8>>);

impl phy::RxToken for RxToken<'_> {
    fn consume<R, F: FnOnce(&[u8]) -> R>(self, f: F) -> R {
        let result = f(&self.0);
        if self.1.len() < MAX_POOLED && self.0.capacity() <= MAX_POOLED_CAPACITY {
            let mut buf = self.0;
            buf.clear();
            self.1.push(buf);
        }
        result
    }
}

impl phy::TxToken for TxToken<'_> {
    fn consume<R, F: FnOnce(&mut [u8]) -> R>(self, len: usize, f: F) -> R {
        let mut packet = self.1.pop().unwrap_or_else(|| Vec::with_capacity(len.max(1280)));
        packet.resize(len, 0);
        let result = f(&mut packet);
        if self.0.len() < MAX_QUEUED {
            self.0.push_back(packet);
        } else if self.1.len() < MAX_POOLED && packet.capacity() <= MAX_POOLED_CAPACITY {
            packet.clear();
            self.1.push(packet);
        }
        result
    }
}

impl phy::Device for QueueDevice {
    type RxToken<'a> = RxToken<'a>;
    type TxToken<'a> = TxToken<'a>;

    fn receive(&mut self, _timestamp: Instant) -> Option<(RxToken<'_>, TxToken<'_>)> {
        let packet = self.rx.pop_front()?;
        Some((RxToken(packet, &mut self.rx_pool), TxToken(&mut self.tx, &mut self.tx_pool)))
    }

    fn transmit(&mut self, _timestamp: Instant) -> Option<TxToken<'_>> {
        Some(TxToken(&mut self.tx, &mut self.tx_pool))
    }

    fn capabilities(&self) -> DeviceCapabilities {
        let mut caps = DeviceCapabilities::default();
        caps.medium = Medium::Ip;
        caps.max_transmission_unit = self.mtu;
        // WireGuard authenticates every packet, so incoming checksums need no
        // second check; outgoing ones are still computed for the receiver.
        let mut checksum = ChecksumCapabilities::default();
        checksum.ipv4 = Checksum::Tx;
        checksum.udp = Checksum::Tx;
        checksum.tcp = Checksum::Tx;
        checksum.icmpv4 = Checksum::Tx;
        caps.checksum = checksum;
        caps
    }
}
