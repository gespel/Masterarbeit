from scapy.utils import PcapReader
from scapy.layers.inet import IP, TCP, UDP
import argparse
from flowextractor.dataset.flow import FlowTableManager
from tqdm import tqdm
from flowextractor.dataset import sshd_log


def read_pcap(file_path):
    with PcapReader(file_path) as reader:
        return list(reader)

def filter_ssh_packets(packets):
    ssh_packets = []
    for pkt in packets:
        if not pkt.haslayer(IP) or not pkt.haslayer(TCP):
            continue

        tcp = pkt[TCP]
        if tcp.sport == 22 or tcp.dport == 22:
            ssh_packets.append(pkt)
    return ssh_packets

def main():
    arg_parser = argparse.ArgumentParser(description="Extract flows from a pcap file and record packets.")
    arg_parser.add_argument("pcap_file", type=str, help="Path to the pcap file to read")
    arg_parser.add_argument("sshd_log_file", type=str, help="Path to the SSHD log file")
    arg_parser.add_argument("--unidirectional", action="store_true",
                            help="Treat each packet direction as a separate flow (default: bidirectional flows)")

    args = arg_parser.parse_args()

    packets = read_pcap(args.pcap_file)

    flow_manager = FlowTableManager(bidirectional=not args.unidirectional)
    for pkt in tqdm(packets, desc="Processing packets"):
        flow_manager.add_packet(pkt)

    flow_manager.label_ssh_flows(sshd_log.MODE_FILE, args.sshd_log_file)

    print(f"Total packets read: {len(packets)}")
    print(f"Total flows identified: {flow_manager.get_number_of_flows()}")
    #flow_manager.print_flow_table()
    flow_manager.write_flow_vectors_to_csv(f"{args.pcap_file}.csv")

if __name__ == "__main__":
    main()
