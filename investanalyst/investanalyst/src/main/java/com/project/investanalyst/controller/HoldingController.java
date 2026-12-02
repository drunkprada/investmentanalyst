package com.project.investanalyst.controller;

import com.project.investanalyst.dto.HoldingResponse;
import com.project.investanalyst.dto.TradeRequest;
import com.project.investanalyst.dto.TradeResponse;
import com.project.investanalyst.service.HoldingService;
import com.project.investanalyst.service.MarketDataService;
import jakarta.validation.Valid;
import org.springframework.http.HttpStatus;
import org.springframework.web.bind.annotation.*;
import org.springframework.web.server.ResponseStatusException;
import java.math.BigDecimal;
import java.math.RoundingMode;
import java.util.List;
import java.util.Locale;

@RestController
public class HoldingController {
    private final HoldingService holdingService;
    private final MarketDataService marketDataService;

    public HoldingController(HoldingService holdingService, MarketDataService marketDataService) {
        this.holdingService = holdingService;
        this.marketDataService = marketDataService;
    }

    private BigDecimal getExecutionPrice(String ticker) {
        try {
            double latestPrice = marketDataService.getLatestPrice(ticker.toUpperCase(Locale.ROOT));
            BigDecimal price = BigDecimal.valueOf(latestPrice).setScale(2, RoundingMode.HALF_UP);
            if (price.signum() <= 0) {
                throw new IllegalStateException("Invalid execution price");
            }
            return price;
        } catch (IllegalStateException e) {
            System.err.println(e.getMessage());

            if (e.getCause() instanceof
                    org.springframework.web.client.RestClientResponseException http) {
                System.err.println("Provider HTTP status: " + http.getStatusCode());
            } else if (e.getCause() != null) {
                System.err.println(e.getCause().getClass().getName());
            }
            throw new ResponseStatusException(
                    HttpStatus.BAD_GATEWAY,
                    "Unable to retrieve market price", e);
        }
    }

    @GetMapping("/portfolio/{id}/holdings")
    public List<HoldingResponse> getHoldings(@PathVariable Long id) {
        return holdingService.getHoldingsByPortfolioId(id).stream()
                .map(holding -> new HoldingResponse(
                        holding.getId(),
                        holding.getPortfolio().getId(),
                        holding.getTicker(),
                        holding.getAverageCost(),
                        holding.getQuantity()
                ))
                .toList();
    }

    @PostMapping("/portfolio/{id}/buy")
    @ResponseStatus(HttpStatus.NO_CONTENT)
    public void buyStock(@PathVariable Long id, @Valid @RequestBody TradeRequest request) {
        BigDecimal price = getExecutionPrice(request.ticker());
        holdingService.buyStock(id, request.ticker(), request.quantity(), price);
    }

    @PostMapping("/portfolio/{id}/sell")
    @ResponseStatus(HttpStatus.NO_CONTENT)
    public void sellStock(@PathVariable Long id, @Valid @RequestBody TradeRequest request) {
        BigDecimal price = getExecutionPrice(request.ticker());
        holdingService.sellStock(id, request.ticker(), request.quantity(), price);
    }

    @GetMapping("/portfolio/{id}/trades")
    public List<TradeResponse> getTrades(@PathVariable Long id) {
        return holdingService.getTradesByPortfolioId(id).stream()
                .map(trade -> new TradeResponse(
                        trade.getId(),
                        trade.getPortfolio().getId(),
                        trade.getTicker(),
                        trade.getType(),
                        trade.getQuantity(),
                        trade.getExecutionPrice(),
                        trade.getExecutionTime()
                ))
                .toList();
    }
}
