// Offline event-time sidecar for held-out observations, in milliseconds.
// Keep lateral ground track separate from the selected heading.
#include "adsb/ingest/beast_import.hpp"
#include "adsb/modes/decoder.hpp"
#include <array>
#include <cstdio>
#include <string_view>
#include <iomanip>
#include <iostream>
#include <unordered_map>

int main(int argc, char** argv) {
  const bool full = argc == 2 && std::string_view(argv[1]) == "--full";
  if (argc != 1 && !full) return 2;
  using namespace adsb::modes;
  adsb::ingest::BeastImporter importer;
  std::array<unsigned char, 65536> block{};
  std::cout << std::setprecision(16);
  std::unordered_map<unsigned, std::uint64_t> clean, turn;
  unsigned inferred = 0, paired = 0, legacy = 0, military = 0;
  while (auto size = std::fread(block.data(), 1, block.size(), stdin)) {
    importer.feed(block.data(), size, [&](const adsb::record::Record& r) {
      if (r.len != 14 || r.changed_upstream()) return;
      DecodedMsg m;
      const auto status = decode(r.payload, r.len, m);
      const auto t = r.rx_ns;
      if (m.df == 19) ++military;
      if (status == DecodeStatus::kAddressParity && m.comm_b.bds == 0x50) {
        // Count candidates only, using a conservative clean DF17 anchor.
        if (!clean.contains(m.icao) || t - clean.at(m.icao) > 60000000000ULL) return;
        ++inferred;
        if (turn.contains(m.icao) && t > turn.at(m.icao) && t - turn.at(m.icao) <= 30000000000ULL) ++paired;
        turn[m.icao] = t;
      }
      if (status != DecodeStatus::kOk || m.df != 17) return;
      clean[m.icao] = t;
      if (m.tc == 29 && m.subtype == 0) ++legacy;
      const auto origin = importer.stats().first_rx_ns;
      if (!full && (t < origin + 4 * 86400000000000ULL || t >= origin + 5 * 86400000000000ULL)) return;
      if (m.tc == 19 && m.has(kFieldTrack)) {
        std::cout << m.icao << ' ' << static_cast<double>(t)/1e6 << " 19 " << m.track_deg
                  << ' ' << static_cast<int>(m.velocity_accuracy) << '\n';
      } else if (m.tc == 29 && m.has(kFieldTargetState) && (m.target.valid & TargetState::kHeading)) {
        std::cout << m.icao << ' ' << static_cast<double>(t)/1e6 << " 29 " << m.target.selected_heading_deg << " 0\n";
      }
    });
  }
  auto& p = importer.parser_stats();
  std::cerr << importer.stats().written << " records, DF17-anchored BDS50 candidates " << inferred
            << ", adjacent within 30s " << paired << ", DF17 TC29/0 " << legacy << ", DF19 " << military << '\n';
  return std::ferror(stdin) || !importer.stats().written || p.bad_type || p.truncated ||
         p.skipped_bytes || !std::cout.flush();
}
