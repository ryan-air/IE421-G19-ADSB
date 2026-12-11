#pragma once

#include <iosfwd>
#include <optional>
#include <string>
#include <vector>

namespace adsb::sim {

// Local WGS-84 elevation raster, read from an Esri ASCII grid. Coordinates
// are in degrees and elevations are metres above mean sea level.
class TerrainGrid {
 public:
  static std::optional<TerrainGrid> read(std::istream& input, std::string& why);
  [[nodiscard]] std::optional<double> elevation_m(double lat, double lon) const;
  [[nodiscard]] double cell_size_deg() const { return cell_; }
  [[nodiscard]] double west_deg() const { return west_; }
  [[nodiscard]] double south_deg() const { return south_; }

 private:
  TerrainGrid() = default;
  int cols_ = 0, rows_ = 0;
  double west_ = 0.0, south_ = 0.0, cell_ = 0.0;
  std::vector<float> elevations_;
};

}  // namespace adsb::sim
