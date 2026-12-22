// Copyright (C) 2026 Leonardo Capossio - bard0 design
// SPDX-License-Identifier: Apache-2.0
// Author: Leonardo Capossio - bard0 design - hello@bard0.com
//
// Line filter around the packet builders and parser of gen740/spw_rmap
// (third_party/gen740_spw_rmap, MIT), an RMAP implementation written
// independently of this repository. tests/interop/gen_corpus.py drives it to
// build the interoperability corpus; nothing here runs during simulation.
//
// One request per input line, fields separated by spaces, byte strings as
// hex ("-" for empty); one response line per request:
//   R  path tla raddr ila tid key ext addr len inc             -> hex | ERR
//   W  path tla raddr ila tid key ext addr inc reply verify data -> hex | ERR
//   RR rpath ila tla tid status ral inc data                   -> hex | ERR
//   WR rpath ila tla tid status ral inc verify                 -> hex | ERR
//   P  packet  -> OK type path raddr rpath ila instr key status tla tid ext
//                    addr len data
//              |  ERR code message
//   C  bytes   -> RMAP CRC-8 of bytes
// Numbers are hexadecimal.

#include <cstdint>
#include <cstdio>
#include <iostream>
#include <sstream>
#include <string>
#include <vector>

#include "spw_rmap/crc.hh"
#include "spw_rmap/packet_builder.hh"
#include "spw_rmap/packet_parser.hh"

namespace {

using Bytes = std::vector<uint8_t>;

auto FromHex(const std::string& s) -> Bytes {
  Bytes out;
  if (s == "-") {
    return out;
  }
  for (size_t i = 0; i + 1 < s.size(); i += 2) {
    out.push_back(static_cast<uint8_t>(std::stoul(s.substr(i, 2), nullptr, 16)));
  }
  return out;
}

auto ToHex(std::span<const uint8_t> b) -> std::string {
  if (b.empty()) {
    return "-";
  }
  std::string out;
  char buf[3];
  for (const auto x : b) {
    std::snprintf(buf, sizeof buf, "%02x", x);
    out += buf;
  }
  return out;
}

auto Num(std::istringstream& in) -> uint32_t {
  std::string s;
  in >> s;
  return static_cast<uint32_t>(std::stoul(s, nullptr, 16));
}

auto Hex(std::istringstream& in) -> Bytes {
  std::string s;
  in >> s;
  return FromHex(s);
}

auto Emit(const std::expected<size_t, std::error_code>& r, const Bytes& buf) -> std::string {
  if (!r) {
    return "ERR " + r.error().message();
  }
  return ToHex(std::span<const uint8_t>(buf).first(*r));
}

auto Handle(const std::string& line) -> std::string {
  std::istringstream in(line);
  std::string op;
  in >> op;
  static Bytes buf(1 << 25);   // largest packet: 16 MiB of data plus headers
  if (op == "R") {
    const auto path = Hex(in);
    spw_rmap::ReadPacketConfig c{};
    c.target_spw_address = path;
    c.target_logical_address = static_cast<uint8_t>(Num(in));
    const auto raddr = Hex(in);
    c.reply_address = raddr;
    c.initiator_logical_address = static_cast<uint8_t>(Num(in));
    c.transaction_id = static_cast<uint16_t>(Num(in));
    c.key = static_cast<uint8_t>(Num(in));
    c.extended_address = static_cast<uint8_t>(Num(in));
    c.address = Num(in);
    c.data_length = Num(in);
    c.increment_mode = Num(in) != 0;
    return Emit(spw_rmap::BuildReadPacket(c, buf), buf);
  }
  if (op == "W") {
    const auto path = Hex(in);
    spw_rmap::WritePacketConfig c{};
    c.target_spw_address = path;
    c.target_logical_address = static_cast<uint8_t>(Num(in));
    const auto raddr = Hex(in);
    c.reply_address = raddr;
    c.initiator_logical_address = static_cast<uint8_t>(Num(in));
    c.transaction_id = static_cast<uint16_t>(Num(in));
    c.key = static_cast<uint8_t>(Num(in));
    c.extended_address = static_cast<uint8_t>(Num(in));
    c.address = Num(in);
    c.increment_mode = Num(in) != 0;
    c.reply = Num(in) != 0;
    c.verify_mode = Num(in) != 0;
    const auto data = Hex(in);
    c.data = data;
    return Emit(spw_rmap::BuildWritePacket(c, buf), buf);
  }
  if (op == "RR" || op == "WR") {
    const auto rpath = Hex(in);
    const auto ila = static_cast<uint8_t>(Num(in));
    const auto tla = static_cast<uint8_t>(Num(in));
    const auto tid = static_cast<uint16_t>(Num(in));
    const auto status = static_cast<spw_rmap::PacketStatusCode>(Num(in));
    const auto ral = static_cast<uint8_t>(Num(in));
    const bool inc = Num(in) != 0;
    if (op == "RR") {
      const auto data = Hex(in);
      spw_rmap::ReadReplyPacketConfig c{};
      c.reply_spw_address = rpath;
      c.initiator_logical_address = ila;
      c.target_logical_address = tla;
      c.transaction_id = tid;
      c.status = status;
      c.reply_address_length = ral;
      c.increment_mode = inc;
      c.data = data;
      return Emit(spw_rmap::BuildReadReplyPacket(c, buf), buf);
    }
    spw_rmap::WriteReplyPacketConfig c{};
    c.reply_spw_address = rpath;
    c.initiator_logical_address = ila;
    c.target_logical_address = tla;
    c.transaction_id = tid;
    c.status = status;
    c.reply_address_length = ral;
    c.increment_mode = inc;
    c.verify_mode = Num(in) != 0;
    return Emit(spw_rmap::BuildWriteReplyPacket(c, buf), buf);
  }
  if (op == "C") {
    const auto data = Hex(in);
    char out[3];
    std::snprintf(out, sizeof out, "%02x", spw_rmap::crc::CalcCrc(data));
    return out;
  }
  if (op == "P") {
    const auto pkt = Hex(in);
    const auto r = spw_rmap::ParseRMAPPacket(pkt);
    if (!r) {
      return "ERR " + std::to_string(r.error().value()) + " " + r.error().message();
    }
    const auto& p = *r;
    std::ostringstream o;
    o << std::hex << "OK " << static_cast<int>(p.type) << ' ' << ToHex(p.target_spw_address)
      << ' ' << ToHex(p.reply_address) << ' ' << ToHex(p.reply_spw_address) << ' '
      << int{p.initiator_logical_address} << ' ' << int{p.instruction} << ' ' << int{p.key}
      << ' ' << static_cast<int>(p.status) << ' ' << int{p.target_logical_address} << ' '
      << p.transaction_id << ' ' << int{p.extended_address} << ' ' << p.address << ' '
      << p.data_length << ' ' << ToHex(p.data);
    return o.str();
  }
  return "ERR unknown request";
}

}  // namespace

auto main() -> int {
  std::string line;
  while (std::getline(std::cin, line)) {
    if (line.empty()) {
      continue;
    }
    std::cout << Handle(line) << '\n' << std::flush;
  }
  return 0;
}
